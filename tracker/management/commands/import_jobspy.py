import re
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone
from jobspy import scrape_jobs
from jobspy.seek import Country, ScraperInput, Seek, TLSRotating, create_session, markets

from tracker.alerts import job_link
from tracker.descriptions import readable_text
from tracker.ingestion import ingest
from tracker.job_search import DEFAULT_LIMIT, LOOKBACK_DAYS, MLOPS_TITLE, PROVIDERS, TECHNICAL_LEAD, role_issue, searches, title_matches, work_filter
from tracker.models import ImportRun


def provider_error(error):
    # Raw provider diagnostics can include request URLs and response bodies.
    if not error:
        return ""
    if re.search(r"\b429\b|rate limited", str(error), re.I):
        return "HTTP 429"
    status = re.search(r"\b(?:HTTP(?: Error)?|response status code)[: ]+([45]\d\d)\b", str(error), re.I)
    return f"HTTP {status[1]}" if status else "Provider request failed"


def blocked_status(warnings):
    for warning in warnings:
        status = provider_error(warning)
        if status in ("HTTP 403", "HTTP 429"):
            return status
    return ""


class SeekDetails(Seek):
    """Use JobSpy's SEEK detail parser, with one lookup per unique ad per run."""

    def __init__(self):
        super().__init__()
        self.scraper_input = ScraperInput(country_indeed=Country.AUSTRALIA, description_format="html")
        self.market = markets[Country.AUSTRALIA]
        self.session = create_session(TLSRotating([]), self.scraper_input)
        self.descriptions = {}

    def description(self, external_id):
        if external_id not in self.descriptions:
            key = f"seek-{external_id}"
            self.warnings.clear()
            result = self._fetch_details([key])
            blocked = blocked_status(self.warnings)
            if blocked:
                raise CommandError(f"{blocked} retrieving SEEK details")
            self.descriptions[external_id] = readable_text(result.get(key, {}).get("description"))
        return self.descriptions[external_id]


def classify_row(provider, row, relevant):
    title = row["title"]
    description = readable_text(row.get("description"))
    if role_issue(title, description, relevant, row.get("company")):
        return "filtered_title"
    return work_filter(provider, row, description, allow_unknown_tenure=provider == "linkedin") or "inbox"


def incremental_requests(board, requests, now):
    """Rotate after interruption and widen each term's window from its last success."""
    history = ImportRun.objects.filter(
        Q(counts__scheduled=True) | Q(counts__scheduled__isnull=True),
        board=board, finished__isnull=False,
    ).order_by("-pk")
    previous = history.first()
    if previous and previous.error:
        for i, params in enumerate(requests):
            if params["search_term"] == previous.counts.get("query"):
                requests = requests[i+1:] + requests[:i+1]
                break
    for params in requests:
        last = history.filter(error="", counts__query=params["search_term"]).first()
        if last:
            # A CronJob retry should not repeat completed searches from this UTC day.
            if last.finished.date() == now.date():
                continue
            days = min(LOOKBACK_DAYS, (now.date() - last.finished.date()).days + 1)
            params["hours_old"] = max(params["hours_old"], 24 * days)
        yield params


class Command(BaseCommand):
    help = "Discover Australian remote jobs directly on SEEK and LinkedIn via JobSpy."

    def add_arguments(self, parser):
        parser.add_argument("--site", choices=PROVIDERS, action="append")
        parser.add_argument("--query", help="Run one keyword search instead of the scheduled role families")
        parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Maximum results per site")
        parser.add_argument("--days", type=int, choices=range(1, LOOKBACK_DAYS + 1), metavar="DAYS",
                            help="Explicit manual lookback (1–60 days); provider cooldowns still apply")

    def handle(self, site, query, limit, days, **options):
        if not 1 <= limit <= 1000 or (query is not None and not query.strip()):
            raise CommandError("Specify a nonempty search query and a limit from 1 to 1000.")
        failures = []
        relevant = re.compile(settings.JOB_TITLE_PATTERN)
        for provider in dict.fromkeys(site or PROVIDERS):
            board = f"jobspy:{provider}"
            if ImportRun.objects.filter(
                Q(error__contains="HTTP 403") | Q(error__contains="429"),
                board=board, finished__gt=timezone.now() - timedelta(hours=24),
            ).exists():
                self.stderr.write(f"{board}: skipping during 24-hour provider cooldown")
                continue
            requests = list(searches(provider, query, limit))
            scheduled = query is None and days is None
            if days:
                for params in requests:
                    params["hours_old"] = 24 * days
            if scheduled:
                requests = list(incremental_requests(board, requests, timezone.now()))
                if not requests:
                    self.stdout.write(f"{board}: already searched today")
                    continue
            details = SeekDetails() if provider == "seek" else None
            try:
                for params in requests:
                    error = self.import_search(provider, board, params, relevant, scheduled=scheduled, details=details)
                    if error:
                        if "HTTP 403" in error or "HTTP 429" in error:
                            self.stderr.write(f"{board}: {error}; incomplete coverage, deferring searches for 24 hours")
                        else:
                            failures.append(f"{board}: {error}")
                        break
            finally:
                if details:
                    details.session.close()
        if failures:
            raise CommandError("; ".join(failures))

    def import_search(self, provider, board, params, relevant, scheduled, details):
        run = ImportRun.objects.create(board=board)
        counts = dict(new=0, changed=0, unchanged=0, skipped=0, filtered_title=0,
                      filtered_employment=0, filtered_remote=0, filtered_client_work=0)
        try:
            jobs = scrape_jobs(**params)
            run.error = provider_error(jobs.attrs.get("errors", {}).get(provider, ""))
            warnings = jobs.attrs.get("warnings", {}).get(provider, [])
            if warnings:
                self.stderr.write(f"{provider}: {len(warnings)} provider warnings")
            blocked = blocked_status(warnings) or blocked_status([run.error])
            if blocked and not run.error:
                run.error = f"{blocked} while retrieving details"
            for row in jobs.fillna("").to_dict("records"):
                identity = job_link(row.get("job_url") or "")
                title = row.get("title", "").strip()
                if not identity or identity[0] != provider:
                    counts["skipped"] += 1
                    continue
                _, external_id, url = identity
                candidate = title_matches(title, relevant) or TECHNICAL_LEAD.search(title) or MLOPS_TITLE.search(title)
                if details and candidate and not readable_text(row.get("description")):
                    if blocked:
                        counts["skipped"] += 1
                        run.outcomes[external_id] = "details deferred"
                        continue
                    row["description"] = details.description(external_id)
                    if not row["description"]:
                        counts["skipped"] += 1
                        run.outcomes[external_id] = "missing description"
                        self.stderr.write(f"SEEK {external_id}: no description; skipping")
                        continue
                stage = classify_row(provider, row, relevant) if title else "skipped"
                if provider == "linkedin":
                    run.outcomes[external_id] = stage
                if stage not in ("inbox", "tenure_check", "remote_check"):
                    counts[stage] += 1
                    continue
                description = readable_text(row.get("description"))
                fields = {"url": url, "title": title}
                for key in ("company", "location"):
                    if row.get(key):
                        fields[key] = row[key]
                if description:
                    fields["description"] = description
                result = ingest(board, external_id, fields, initial_stage=stage)
                counts[result] += 1
                if provider == "linkedin":
                    run.outcomes[external_id] = f"{result}: {stage}"
        except Exception as exc:
            run.error = f"{type(exc).__name__}: {provider_error(exc)}"
        finally:
            run.counts = {**counts, "query": params["search_term"], "requested": params["results_wanted"],
                          "hours_old": params["hours_old"], "scheduled": scheduled}
            run.finished = timezone.now()
            run.save()
        self.stdout.write(f"{board}: {counts}")
        return run.error
