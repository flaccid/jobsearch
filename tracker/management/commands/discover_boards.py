import json
import re
from urllib.error import HTTPError
from urllib.request import urlopen

from django.core.management.base import BaseCommand
from django.utils.text import slugify

from tracker.models import EmployerBoard, Opportunity


def company_key(name):
    return re.sub(r"[^a-z0-9]", "", name.casefold())


class Command(BaseCommand):
    help = "Suggest verified Greenhouse boards for employers seen on LinkedIn or SEEK."

    def handle(self, **options):
        jobs = Opportunity.objects.filter(listings__board__in=["jobspy:seek", "jobspy:linkedin"]).exclude(
            stage__startswith="closed").exclude(company="").order_by("priority", "-created")
        seen = set(EmployerBoard.objects.values_list("slug", flat=True))
        checked = 0
        for job in jobs:
            slug = slugify(job.company).replace("-", "")
            if not slug or len(slug) > 100 or slug in seen:
                continue
            seen.add(slug)
            try:
                with urlopen(f"https://boards-api.greenhouse.io/v1/boards/{slug}", timeout=8) as response:
                    name = json.load(response).get("name", "")
                if name and company_key(name) == company_key(job.company):
                    EmployerBoard.objects.get_or_create(slug=slug, defaults={
                        "company": job.company, "evidence": job,
                        "reason": f"Employer found via {job.title}; Greenhouse board name matched.",
                    })
            except HTTPError as exc:
                if exc.code == 429:
                    break
                if exc.code != 404:
                    self.stderr.write(f"{slug}: HTTP {exc.code}")
            except (OSError, ValueError) as exc:
                self.stderr.write(f"{slug}: {type(exc).__name__}")
            checked += 1
            if checked >= 25:
                break
