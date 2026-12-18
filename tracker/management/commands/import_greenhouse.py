import json
import re
from datetime import datetime
from urllib.error import URLError
from urllib.request import urlopen

from django.core.exceptions import ValidationError
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import URLValidator
from django.utils import timezone
from tracker.descriptions import readable_text

from tracker.ingestion import ingest
from tracker.models import ImportRun
from tracker.eligibility import AU
from tracker.pilot import assess


def snapshot(raw, company):
    url = raw["absolute_url"]
    # Some employer boards still advertise their HTTPS careers page as HTTP.
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    URLValidator(schemes=["https"])(url)
    title = raw["title"].strip()
    if not title or not raw["id"]:
        raise ValueError("Missing identity")
    return dict(title=title, url=url, company=company, location=raw["location"]["name"],
                description=readable_text(raw.get("content")))


class Command(BaseCommand):
    help = "Import a public Greenhouse employer board. Defaults to Australian locations."

    def add_arguments(self, parser):
        parser.add_argument("--board", default="gitlab")
        parser.add_argument("--company", help="Display name (defaults to board slug, or GitLab)")
        parser.add_argument("--location", default="Australia", help="Location substring; empty matches all")

    def handle(self, board, company, location, **options):
        if not settings.GREENHOUSE_IMPORT_ENABLED:
            raise CommandError("Employer feed ingestion requires JOB_SEARCH_LIVE_FEEDS=1.")
        if not re.fullmatch(r"[a-z0-9-]{1,100}", board):
            raise CommandError("Invalid board slug")
        company = company or ("GitLab" if board == "gitlab" else board)
        run = ImportRun.objects.create(board=board)
        counts = dict(new=0, changed=0, unchanged=0, filtered=0, malformed=0)
        try:
            url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
            with urlopen(url, timeout=45) as response:
                jobs = json.load(response)["jobs"]
            if not isinstance(jobs, list):
                raise ValueError("Expected a list of jobs")
            for raw in jobs:
                try:
                    place = raw["location"]["name"]
                    if location.casefold() not in ("", "australia") and location.casefold() not in place.casefold():
                        counts["filtered"] += 1
                        continue
                    fields = snapshot(raw, company)
                    published = raw.get("first_published")
                    tenure = ", ".join(str(item["value"]) for item in raw.get("metadata") or []
                                       if item.get("value") and item["name"].casefold() in
                                       {"employee type", "employment type", "job type", "employment status"})
                    # A remote workplace label in a posting title/location is employer evidence;
                    # a mention of remote systems or customers in the body is not.
                    remote = re.search(r"\bremote\s*(?:$|[-;,|)])", fields["title"], re.I) or re.search(
                        r"(?:^|[,(;|]\s*)remote\s*(?:$|[-,);|])", place, re.I)
                    job = dict(**fields, text=fields["description"], au=bool(AU.search(place)),
                               published=datetime.fromisoformat(published).timestamp() if published else 0,
                               workplace="remote" if remote else "", tenure=tenure)
                    outcome = assess(job, timezone.now(), allow_unknown_tenure=True)
                    if outcome not in ("review", "tenure_check", "remote_check"):
                        counts[outcome] = counts.get(outcome, 0) + 1
                        continue
                    if tenure:
                        fields["description"] = f"Employer employment type: {tenure}\n\n{fields['description']}"
                except (KeyError, TypeError, AttributeError, ValueError, ValidationError):
                    counts["malformed"] += 1
                    continue
                stage = "inbox" if outcome == "review" else outcome
                counts[ingest(board, str(raw["id"]), fields, initial_stage=stage)] += 1
        except (URLError, OSError, ValueError, TypeError, KeyError) as exc:
            run.error = f"Feed unavailable or invalid: {type(exc).__name__}"
            raise CommandError(run.error) from exc
        except Exception as exc:
            run.error = f"Import failed: {type(exc).__name__}"
            raise
        finally:
            run.finished = timezone.now()
            run.counts = counts
            run.save()
        self.stdout.write(str(counts))
