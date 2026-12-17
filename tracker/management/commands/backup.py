import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from tracker.backup import create_snapshot, digest, verify_snapshot


class Command(BaseCommand):
    help = "Create a verified private SQLite backup or check an isolated restore."

    def add_arguments(self, parser):
        parser.add_argument("--directory", type=Path, default=settings.DATA / "backups")
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--check", type=Path, help="Restore a snapshot to temporary storage and verify it.")
        mode.add_argument("--job-uid", type=UUID, help="Reuse the verified pre-refresh snapshot on Kubernetes Job retries.")

    def handle(self, directory, check, job_uid, **options):
        try:
            if check:
                with tempfile.TemporaryDirectory() as tmp:
                    restored = Path(tmp) / "inbox.sqlite3"
                    shutil.copyfile(check, restored)
                    self.stdout.write(f"Verified restore: {verify_snapshot(restored)}")
                return
            if job_uid is not None:
                job_uid = UUID(str(job_uid))  # call_command keyword arguments bypass argparse.
            path, summary = self.create(directory, job_uid)
            self.stderr.write(f"Verified backup: {summary}")
            if job_uid:
                self.stderr.write(f"Snapshot SHA-256: {digest(path)}")
            self.stdout.write(str(path))
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise CommandError(f"Backup verification failed: {exc}") from exc

    def create(self, directory, job_uid):
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        name = f"inbox-job-{job_uid}.sqlite3" if job_uid else timezone.now().strftime("inbox-%Y%m%dT%H%M%S%fZ.sqlite3")
        path = directory / name
        if job_uid and path.exists():
            return path, verify_snapshot(path)
        fd, temporary = tempfile.mkstemp(dir=directory)
        os.close(fd)
        try:
            summary = create_snapshot(settings.DATABASES["default"]["NAME"], temporary)
            if job_uid:
                # Never overwrite the first snapshot if two pods overlap.
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    summary = verify_snapshot(path)
            else:
                os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return path, summary
