"""Agent interface: default to a read-only JSON report; approvals use saved batch IDs."""
import json
import sys
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from tracker.discovery import commit_batch, current_batch, report, save_batch
from tracker.discovery_input import MAX_BYTES, parse_inputs
from tracker.models import ImportRun, Opportunity


def read_files(paths):
    for path in paths:
        if path == "-":
            yield sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            with Path(path).open("rb") as stream:
                yield stream.read(MAX_BYTES + 1)


def daily():
    since = timezone.now() - timedelta(days=1)
    recent = Opportunity.objects.filter(created__gte=since).order_by("-created")
    return {
        "since": since.isoformat(),
        "sources": {key: {"finished": run.finished.isoformat() if run and run.finished else None,
                          "success_in_window": bool(run and run.finished and run.finished >= since and not run.error)}
                    for key, run in ImportRun.source_checks().items()},
        "already_added": list(recent.values("pk", "company", "title", "stage", "location")),
    }


class Command(BaseCommand):
    help = "Compare LinkedIn results offline. Use --save for a private review, then --commit TOKEN --select IDs."

    def add_arguments(self, parser):
        parser.add_argument("--input", action="append", metavar="FILE", help="Repeat for JSON, links or HTML. '-' reads stdin.")
        parser.add_argument("--format", choices=["json"], default="json")
        parser.add_argument("--user", help="Active staff username for private matches, saved reviews and imports")
        parser.add_argument("--daily", action="store_true", help="Include recent opportunities and source status")
        parser.add_argument("--include-text", action="store_true", help="Include supplied posting text for agent review")
        parser.add_argument("--review", action="store_true", help="Read the current saved batch")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true", help="Report only (default)")
        mode.add_argument("--save", action="store_true", help="Replace your 24-hour review; no imports")
        mode.add_argument("--commit", metavar="TOKEN")
        parser.add_argument("--select", nargs="+", metavar="LINKEDIN_ID")
        parser.add_argument("--earmark", nargs="+", metavar="LINKEDIN_ID")

    def handle(self, **options):
        user = None
        if options["user"]:
            user = get_user_model().objects.filter(username=options["user"], is_active=True, is_staff=True).first()
            if not user or not user.has_perm("tracker.view_opportunity"):
                raise CommandError("An active staff user with opportunity access is required.")
        paths = options["input"] or []
        commit = options["commit"]
        if (options["save"] or options["review"] or commit is not None) and not user:
            raise CommandError("Specify --user for saved reviews or imports.")
        if options["select"] or options["earmark"]:
            if not commit:
                raise CommandError("Selections require --commit TOKEN.")
        try:
            if commit is not None:
                if paths or options["daily"] or options["review"] or not user.has_perm("tracker.add_opportunity"):
                    raise CommandError("Import requires add permission and an existing review; do not supply new input.")
                imported = commit_batch(user, commit, set(options["select"] or []), set(options["earmark"] or []))
                return json.dumps({"imported": imported})
            batch = None
            if options["review"]:
                if paths or options["save"]:
                    raise CommandError("Use --review alone to read the current batch.")
                batch = current_batch(user)
                if not batch:
                    raise CommandError("No current review. Supply saved results with --input.")
                payload = batch.payload
            else:
                if not paths and not options["daily"]:
                    raise CommandError("Specify --input, --daily or --review.")
                payload = parse_inputs(read_files(paths))
                if options["save"]:
                    batch = save_batch(user, payload)
            output = report(payload, user)
            if options["include_text"]:
                for result, row in zip(output["results"], payload["jobs"], strict=True):
                    result["description"] = row["description"]
            if batch:
                output.update(token=str(batch.token), saved_at=batch.created.isoformat())
            if options["daily"]:
                output["daily"] = daily()
            if not paths and not batch:
                output["warnings"].append("No LinkedIn results supplied. Search links only; no live search performed.")
            return json.dumps(output, ensure_ascii=False, indent=2)
        except (OSError, ValueError) as error:
            raise CommandError(str(error)) from error
