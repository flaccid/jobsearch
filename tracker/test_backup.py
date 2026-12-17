import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from io import StringIO
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from .backup import compare_history, readonly
from .letter_pdf import letter_pdf
from .models import AdScreenshot, Application, CareerRelease, Opportunity


class BackupTests(TransactionTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "live.sqlite3"
        self.directory = Path(tmp.name) / "backups"
        pdf = letter_pdf("Example")
        release = CareerRelease.objects.create(
            owner=get_user_model().objects.create_superuser("applicant"), resume=pdf, cv=pdf,
            checksums=dict.fromkeys(("resume", "cv"), hashlib.sha256(pdf).hexdigest()),
        )
        application = Application.objects.create(
            job=Opportunity.objects.create(title="Engineer", stage="applied"), release=release,
            snapshot={"description": "Saved ad", "title": "Engineer", "company": "Example", "location": "",
                      "url": "https://example.org/job"}, destination="https://example.org/job",
            submitted=timezone.now(), receipt="Private reference", letter="Private letter",
        )
        AdScreenshot.objects.create(application=application, png=b"image", backfilled=False,
                                    sha256=hashlib.sha256(b"image").hexdigest())
        application.submitted_files.create(filename="notes.txt", content=b"notes",
                                           sha256=hashlib.sha256(b"notes").hexdigest())
        variant = letter_pdf("Job-specific résumé")
        application.tailored = application.variants.create(version=1, content=variant, approved=timezone.now(),
                                                           sha256=hashlib.sha256(variant).hexdigest())
        application.email_events = [{"outcome": "sent", "recipient": "jobs@example.org"}]
        application.save()
        with closing(sqlite3.connect(self.source)) as db:
            connection.connection.backup(db)

    def backup(self, **options):
        out, err = StringIO(), StringIO()
        with patch("tracker.management.commands.backup.settings") as settings:
            settings.DATABASES = {"default": {"NAME": self.source}}
            call_command("backup", directory=self.directory, stdout=out, stderr=err, **options)
        self.assertNotIn("Private reference", out.getvalue() + err.getvalue())
        path = Path(out.getvalue().strip())
        if options.get("job_uid"):
            self.assertIn(f"Snapshot SHA-256: {hashlib.sha256(path.read_bytes()).hexdigest()}", err.getvalue())
        return path

    @skipUnless(all(shutil.which(tool) for tool in ("age", "age-keygen", "rclone")), "Requires age and rclone")
    def test_encrypted_recovery_without_live_volume(self):
        snapshot = self.backup()
        expected = hashlib.sha256(snapshot.read_bytes()).digest()
        root = self.source.parent
        remote = root / "vault"
        remote.mkdir()
        identity = root / "recovery.agekey"
        wrong = root / "wrong.agekey"
        for key in (identity, wrong):
            subprocess.run(["age-keygen", "-o", key], check=True, stderr=subprocess.DEVNULL)
        recipient = subprocess.check_output(["age-keygen", "-y", identity], text=True).strip()
        config = root / "rclone.conf"
        config.write_text("[fixture]\ntype = local\n")
        env = {"PATH": os.environ["PATH"], "HOME": str(root), "RCLONE_CONFIG": str(config)}

        def command(*args, success=True):
            result = subprocess.run([sys.executable, "-m", "tracker.offsite", *args, "--remote", "fixture:vault/daily"],
                                    cwd=root, env={**env, "PYTHONPATH": str(Path(__file__).resolve().parent.parent)},
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode == 0, success, result.stderr)
            self.assertNotIn("Private reference", result.stdout + result.stderr)
            return result.stdout

        checksum = command("upload", snapshot, "--recipient", recipient).splitlines()[-1]
        ciphertext = remote / "daily" / f"{checksum}.age"
        self.assertEqual(list(remote.rglob("*.*")), [ciphertext])
        self.assertTrue(ciphertext.read_bytes().startswith(b"age-encryption.org/v1"))
        self.assertNotIn(b"Private reference", ciphertext.read_bytes())
        self.source.unlink()
        shutil.rmtree(self.directory)
        restored = root / "recovered.sqlite3"
        command("recover", checksum, "--identity", wrong, "--output", restored, success=False)
        self.assertFalse(restored.exists())
        args = ("recover", checksum, "--identity", identity, "--output", restored)
        self.assertIn("1 submitted, 1 receipts, 1 archived screenshots, 1 submitted files", command(*args))
        self.assertEqual(restored.stat().st_mode & 0o777, 0o600)
        command(*args, success=False)
        self.assertEqual(hashlib.sha256(restored.read_bytes()).digest(), expected)
        restored.unlink()
        ciphertext.write_bytes(ciphertext.read_bytes()[:-1])
        command(*args, success=False)
        self.assertFalse(restored.exists())

    def test_job_retries_preserve_and_reverify_original_snapshot(self):
        from uuid import uuid4
        uid = uuid4()
        path = self.backup(job_uid=uid)
        with closing(sqlite3.connect(self.source)) as live:
            live.execute("UPDATE tracker_application SET receipt = 'After refresh'")
            live.commit()
        self.assertEqual(self.backup(job_uid=uid), path)
        with closing(readonly(path)) as db:
            self.assertEqual(db.execute("SELECT receipt FROM tracker_application").fetchone()[0], "Private reference")
        self.assertNotEqual(self.backup(job_uid=uuid4()), path)
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE tracker_adscreenshot SET png = x'00'")
            db.commit()
        with self.assertRaisesMessage(CommandError, "Archived ad checksum mismatch"):
            self.backup(job_uid=uid)

    def test_isolated_restore_without_source_and_changed_receipt(self):
        path = self.backup()
        with closing(sqlite3.connect(self.source)) as live, closing(readonly(path)) as snapshot:
            live.execute("UPDATE tracker_application SET receipt = 'Changed'")
            with self.assertRaisesMessage(CommandError, "differs from source"):
                compare_history(live, snapshot)
        self.source.unlink()
        output = StringIO()
        call_command("backup", "--check", str(path), stdout=output)
        self.assertIn("1 submitted, 1 receipts, 1 archived screenshots, 1 submitted files", output.getvalue())

    def test_restored_owner_access_without_live_records(self):
        path = self.backup()
        self.source.unlink()
        # Replace only the disposable Django test database with the saved snapshot.
        Application.objects.update(receipt="Changed after backup")
        AdScreenshot.objects.all().delete()
        with closing(readonly(path)) as snapshot:
            snapshot.backup(connection.connection)
        draft = Application.objects.get()
        pk = draft.job_id
        page = reverse("application", args=[pk])
        ad = reverse("archived_ad", args=[pk])
        attachment = reverse("submitted_file", args=[pk, draft.submitted_files.get().pk])
        document = reverse("application_file", args=[pk, "document"])
        letter = reverse("application_file", args=[pk, "letter"])
        self.client.force_login(draft.release.owner)
        self.assertContains(self.client.get(page), "Private reference")
        self.assertContains(self.client.get(ad + "?text=1"), "Saved ad")
        self.assertEqual(self.client.get(ad + "?image=download").content, b"image")
        self.assertContains(self.client.get(page), "jobs@example.org")
        self.assertNotEqual(draft.tailored.content, draft.release.resume)
        self.assertEqual(self.client.get(document).content, draft.tailored.content)
        self.assertEqual(self.client.get(letter).content, b"Private letter")
        self.assertEqual(b"".join(self.client.get(attachment).streaming_content), b"notes")
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertEqual(self.client.get(page).status_code, 403)
        for url in (ad, ad + "?image=download", attachment, document, letter):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_damaged_attachment_fails_isolated_check(self):
        path = self.backup()
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE tracker_submittedfile SET content = x'00'")
            db.commit()
        with self.assertRaisesMessage(CommandError, "Submitted attachment checksum mismatch"):
            call_command("backup", "--check", str(path))

    def test_damaged_tailored_pdf_fails_isolated_check(self):
        path = self.backup()
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE tracker_resumevariant SET content = x'00'")
            db.commit()
        with self.assertRaisesMessage(CommandError, "Tailored résumé checksum mismatch"):
            call_command("backup", "--check", str(path))

    def test_damaged_archive_is_not_published(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("UPDATE tracker_adscreenshot SET png = x'00'")
            db.commit()
        with self.assertRaisesMessage(CommandError, "Archived ad checksum mismatch"):
            self.backup()
        self.assertEqual(list(self.directory.iterdir()), [])
