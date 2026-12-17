from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from tracker.ad_archive import capture
from tracker.models import Application


class Command(BaseCommand):
    help = "Backfill missing submitted job ad screenshots, without replacing any existing captures."

    def add_arguments(self, parser):
        parser.add_argument("--recent", action="store_true", help="Only retry submissions from the last two days.")

    def handle(self, recent, **options):
        if not settings.AD_RENDERER:
            raise CommandError("Configure JOB_SEARCH_AD_RENDERER first.")
        missing = Application.objects.filter(submitted__isnull=False, ad_screenshot__isnull=True)
        if recent:
            missing = missing.filter(submitted__gte=timezone.now() - timedelta(days=2))
        for pk, job_id in missing.values_list("pk", "job_id"):
            result = "captured" if capture(pk, backfilled=True) else "text only"
            self.stdout.write(f"Opportunity {job_id}: {result}")
