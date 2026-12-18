import fcntl
import json
import os
import re
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tracker import pilot
from tracker.ingestion import ingest
from tracker.models import EmployerBoard, ImportRun, Listing
from tracker.pilot_review import comparison_keys, observation


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


class Command(BaseCommand):
    help = "Seven-day read-only comparison by default; --publish ingests eligible roles and suggests boards."

    def add_arguments(self, parser):
        parser.add_argument("--directory", type=Path)
        parser.add_argument("--publish", action="store_true")
        parser.add_argument("--board-budget", type=int, default=100)
        parser.add_argument("--recheck-feeds", action="store_true",
                            help="Re-evaluate today's vacancy feeds, leaving board screening and cooldowns intact.")

    def handle(self, directory, board_budget, recheck_feeds, publish, **options):
        directory = directory or settings.DATA / ("source-refresh" if publish else "source-pilot")
        if not 2 <= board_budget <= 100:
            raise CommandError("Choose a Greenhouse request budget between 2 and 100.")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (directory / "pilot.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise CommandError("Pilot already running.") from exc
            self.run_day(directory, board_budget, recheck_feeds, publish)

    def run_day(self, directory, budget, recheck_feeds, publish):
        now = datetime.now(timezone.utc)
        today = now.date().isoformat()
        state_path = directory / "state.json"
        state = read(state_path, {"start": today, "boards": {}, "cooldowns": {}})
        if not publish and now.date() >= date.fromisoformat(state["start"]) + timedelta(days=7):
            self.stdout.write("Seven-day window complete; no source requests made.")
            return
        save(state_path, state)
        path = directory / f"{today}.json"
        day = read(path, {"date": today, "sources": {}})
        baseline = list(Listing.objects.filter(board__in=["jobspy:seek", "jobspy:linkedin"])
                        .values("job__company", "job__title", "job__url"))
        day.pop("baseline", None)
        day["baseline_keys"] = [comparison_keys(row["job__url"], row["job__company"], row["job__title"])
                                for row in baseline]
        urls = {r["job__url"] for r in baseline}
        pairs = {(r["job__company"].casefold(), r["job__title"].casefold()) for r in baseline}
        employers = {re.sub(r"[^a-z0-9]", "", company) for company, _ in pairs}
        last_adzuna = state.get("last_adzuna")
        adapters = {"lever": pilot.lever, "himalayas": pilot.himalayas,
                    "adzuna": lambda: pilot.adzuna(date.fromisoformat(last_adzuna) if last_adzuna else None)}
        if settings.ASHBY_BOARDS:
            adapters["ashby"] = pilot.ashby
        adapters["greenhouse"] = None
        for source, adapter in adapters.items():
            prior = day["sources"].get(source, {})
            if prior.get("complete") and not (adapter and recheck_feeds):
                continue
            cooldown = state["cooldowns"].get(source)
            if cooldown and datetime.fromisoformat(cooldown) > now:
                day["sources"][source] = {**prior, "complete": False, "error": f"Deferred until {cooldown}"}
                save(path, day)
                continue
            result = {"complete": False}
            run = ImportRun.objects.create(board=f"feed:{source}") if publish else None
            try:
                if adapter is None:
                    known = set(EmployerBoard.objects.values_list("slug", flat=True))
                    for board in pilot.screen_boards(known, state["boards"], budget, employers):
                        if publish and board.get("australian"):
                            EmployerBoard.objects.get_or_create(slug=board["slug"], defaults={
                                "company": board["company"], "status": "suggested",
                                "reason": f"{board['australian']} Australian postings. Example: {board['url']}. "
                                          f"Directory: {', '.join(board['sources'])}.",
                            })
                        state["boards"][board["slug"]] = board
                        save(state_path, state)
                    result["screened_total"] = len(state["boards"])
                    result["au_positive_total"] = sum(bool(b.get("australian")) for b in state["boards"].values())
                else:
                    counts = Counter()
                    result["counts"] = counts
                    result["observations" if source == "himalayas" else "candidates"] = []
                    seen = set()
                    for job in adapter():
                        if job["id"] in seen:
                            continue
                        seen.add(job["id"])
                        outcome = pilot.assess(job, now)
                        counts[outcome] += 1
                        expiry = datetime.fromtimestamp(job["expires"], timezone.utc) if job.get("expires") else None
                        eligible = outcome in ("review", "remote_check", "tenure_check")
                        if publish and expiry and not eligible:
                            # An older or newly filtered listing can still supply a deadline.
                            # Don't revive an expired ad without a fresh qualifying result.
                            existing = Listing.objects.filter(board=f"feed:{source}", external_id=pilot.listing_id(job["id"]))
                            if expiry > now:
                                existing = existing.exclude(expires_at__lte=now)
                            existing.update(expires_at=expiry)
                        if eligible:
                            if publish:
                                identity = pilot.listing_id(job["id"])
                                fields = {k: job[k] for k in ("title", "company", "url", "location")}
                                fields["description"] = "\n".join(filter(None, (
                                    job["tenure"], job["workplace"], job["text"],
                                )))
                                stage = "inbox" if outcome == "review" else outcome
                                counts[ingest(f"feed:{source}", identity, fields, initial_stage=stage, expires_at=expiry)] += 1
                            if source == "himalayas":
                                result["observations"].append(observation(job))
                                continue
                            overlap = "no exact match; verify manually"
                            if job["url"] in urls:
                                overlap = "same URL"
                            elif (job["company"].casefold(), job["title"].casefold()) in pairs:
                                overlap = "possible company/title match"
                            result["candidates"].append({
                                **{k: job[k] for k in ("id", "url", "title", "company", "published", "location")},
                                **pilot.evidence(job), "baseline_overlap": overlap, "expires": job.get("expires"),
                            })
                result["complete"] = True
            except (pilot.SourceError, KeyError, TypeError, ValueError, OverflowError) as exc:
                result["error"] = str(exc) if isinstance(exc, pilot.SourceError) else "Invalid provider response"
                if getattr(exc, "retry_at", None):
                    state["cooldowns"][source] = exc.retry_at
                    save(state_path, state)
            day["sources"][source] = result
            save(path, day)
            if source == "adzuna" and result["complete"]:
                state["last_adzuna"] = today
                save(state_path, state)
            if run:
                run.counts = result.get("counts", {k: v for k, v in result.items() if k.endswith("_total")})
                run.error = result.get("error", "")
                run.finished = datetime.now(timezone.utc)
                run.save()
        self.stdout.write(str(path))
        for source, result in day["sources"].items():
            self.stdout.write(f"{source}: {result.get('error') or result.get('counts') or result}")
        if publish and any(not result["complete"] for result in day["sources"].values()):
            raise CommandError("Some sources were unavailable; partial results retained. See Import runs.")
