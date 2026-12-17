"""Exercise the manual lost-response path in fresh processes on disposable SQLite."""
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, SimpleTestCase
from django.urls import reverse

from .letter_pdf import letter_pdf
from .models import Application, CareerRelease, Opportunity


class RestartTests(SimpleTestCase):
    def test_lost_response_and_delayed_receipt(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as directory:
            for step in ("pause", "confirm", "replay"):
                # Only the database crosses the process boundary. No production
                # renderer, provider configuration or session is inherited.
                code = f"from tracker.test_restart import RestartTests; RestartTests().{step}()"
                subprocess.run([sys.executable, "manage.py", "shell", "-c", code],
                               cwd=root, check=True, timeout=45, stdout=subprocess.DEVNULL,
                               env={"JOB_SEARCH_DATA": directory, "HOME": directory})

    def pause(self):
        self.assertFalse((settings.DATA / "inbox.sqlite3").exists())
        settings.STATIC_ROOT.mkdir()
        call_command("migrate", interactive=False, verbosity=0)
        owner = get_user_model().objects.create_superuser("practice")
        pdf = letter_pdf("Fictional applicant")
        release = CareerRelease.objects.create(
            owner=owner, full_name="Alex Example", resume=pdf, cv=pdf,
            checksums=dict.fromkeys(("resume", "cv"), hashlib.sha256(pdf).hexdigest()),
        )
        job = Opportunity.objects.create(company="Example Systems", title="Platform Engineer",
                                         url="https://jobs.lever.co/example/abc/apply")
        client = Client(HTTP_HOST="localhost")
        client.force_login(owner)
        url = reverse("application", args=[job.pk])
        self.assertEqual(client.post(url, {"action": "start", "release": release.pk,
                                           "available": "on"}).status_code, 302)
        self.assertContains(client.get(url), 'id="saved-handoff"')
        # The fictional employer accepted the manual application but its response was lost.
        self.assertEqual(client.post(url, {"action": "verify", "version": 1}).status_code, 302)

    def session(self):
        draft = Application.objects.get()
        client = Client(HTTP_HOST="localhost")
        client.force_login(draft.release.owner)
        return draft, client, reverse("application", args=[draft.job_id])

    def confirm(self):
        draft, client, url = self.session()
        self.assertIsNotNone(draft.uncertain_since)
        self.assertIsNone(draft.submitted)
        self.assertIsNone(draft.job.follow_up)
        self.assertNotContains(client.get(url), 'id="saved-handoff"')
        self.assertEqual(client.get(reverse("prefill_answers", args=[draft.job_id])).status_code, 404)
        self.assertEqual(client.post(url, {"action": "verify", "version": 1}).status_code, 409)
        self.assertEqual(client.post(url, {"action": "resume", "version": 2}).status_code, 409)
        receipt = {"action": "record", "version": 2, "confirmed": "on",
                   "receipt": "DEMO-001", "follow_up": "2030-01-02"}
        with patch("tracker.applications.schedule_capture") as capture:
            self.assertEqual(client.post(url, receipt).status_code, 302)
            self.assertEqual(client.post(url, receipt).status_code, 409)
            capture.assert_called_once_with(draft.pk)

    def replay(self):
        draft, client, url = self.session()
        self.assertEqual(client.post(url, {"action": "record", "version": draft.version,
                                           "confirmed": "on", "receipt": "DEMO-002",
                                           "follow_up": "2030-01-03"}).status_code, 409)
        draft.refresh_from_db()
        self.assertIsNone(draft.uncertain_since)
        self.assertIsNotNone(draft.submitted)
        self.assertEqual(draft.receipt, "DEMO-001")
        self.assertEqual((draft.job.stage, str(draft.job.follow_up)), ("applied", "2030-01-02"))
        self.assertEqual(LogEntry.objects.filter(change_message__startswith="Applied:").count(), 1)
        self.assertContains(client.get(url), "DEMO-001")
        history = reverse("admin:tracker_opportunity_history", args=[draft.job_id])
        self.assertContains(client.get(history), "Applied: recorded manual submission.", count=1)
