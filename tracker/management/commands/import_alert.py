from pathlib import Path
from django.conf import settings

from django.core.management.base import BaseCommand, CommandError

from tracker.alerts import import_alert


class Command(BaseCommand):
    help = "Import saved SEEK and LinkedIn .eml alerts without connecting to a mailbox."

    def add_arguments(self, parser):
        parser.add_argument("files", nargs="+", type=Path)

    def handle(self, files, **options):
        if not settings.EMAIL_IMPORT_ENABLED:
            raise CommandError("Email ingestion is disabled.")
        failures = 0
        for path in files:
            try:
                with path.open("rb") as stream:
                    self.stdout.write(str(import_alert(stream)))
            except (OSError, ValueError) as exc:
                failures += 1
                self.stderr.write(str(exc))
        if failures:
            raise CommandError(f"{failures} message(s) could not be imported.")
