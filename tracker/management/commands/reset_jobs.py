from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from tracker.models import Application, DiscoveryBatch, ImportRun, Listing, Opportunity


class Command(BaseCommand):
    help = "Preview a fresh start; --confirm backs up SQLite and removes all opportunities and their history."

    def add_arguments(self, parser):
        parser.add_argument("--confirm", action="store_true")

    def handle(self, confirm, **options):
        self.stdout.write(f"{Opportunity.objects.count()} opportunities, {Listing.objects.count()} source records. "
                          "Reset includes all stages, notes, snapshots, review history and import runs.")
        if not confirm:
            self.stdout.write("Preview only. Users and employer watchlist entries will be retained.")
            return
        if Application.objects.exists():
            raise CommandError("Reset blocked: this database contains application drafts or submissions.")
        call_command("backup")
        with transaction.atomic():
            LogEntry.objects.filter(content_type=ContentType.objects.get_for_model(Opportunity)).delete()
            Listing.objects.all().delete()
            Opportunity.objects.all().delete()
            ImportRun.objects.all().delete()
            DiscoveryBatch.objects.all().delete()
        self.stdout.write("Reset complete. Run manage.py refresh_jobs to repopulate.")
