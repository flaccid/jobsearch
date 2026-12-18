from django.core.management import call_command
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from django.utils import timezone

from tracker.discovery import REVIEW_TIME
from tracker.models import DiscoveryBatch, EmployerBoard
from tracker.job_search import PROVIDERS


class Command(BaseCommand):
    help = "Refresh monitored employer boards, discovery searches and watchlist suggestions."

    def handle(self, **options):
        DiscoveryBatch.objects.filter(created__lte=timezone.now() - REVIEW_TIME).delete()
        failures = []
        boards = EmployerBoard.objects.filter(status="active") if settings.GREENHOUSE_IMPORT_ENABLED else []
        for board in boards:
            try:
                call_command("import_greenhouse", board=board.slug, company=board.company, location=board.location)
            except CommandError as exc:
                failures.append(f"{board.slug}: {exc}")
        for provider in PROVIDERS:
            if provider not in settings.JOBSPY_SITES:
                self.stdout.write(f"jobspy:{provider}: scheduled searches disabled")
        if settings.JOBSPY_SITES:
            try:
                call_command("import_jobspy", site=list(settings.JOBSPY_SITES))
            except CommandError as exc:
                failures.append(str(exc))
        if settings.LIVE_FEEDS or settings.JOBSPY_SITES:
            call_command("discover_boards")
        if settings.LIVE_FEEDS:
            call_command("pilot_sources", publish=True, directory=settings.DATA / "source-refresh")
        if failures:
            raise CommandError("; ".join(failures))
