"""Verify application history without printing private records."""
import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import zip_longest
from pathlib import Path

from django.core.management.base import CommandError


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def compare_history(source, copy):
    for table in ("tracker_application", "tracker_adscreenshot", "tracker_careerrelease",
                  "tracker_packetversion", "tracker_savedanswer", "tracker_contactprofile", "tracker_submittedfile",
                  "tracker_handoffissue", "tracker_resumevariant"):
        query = f"SELECT * FROM {table} ORDER BY id"
        for original, restored in zip_longest(source.execute(query), copy.execute(query)):
            if original != restored:
                raise CommandError(f"Backup differs from source: {table}.")


def verify_snapshot(path):
    with closing(readonly(path)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise CommandError("SQLite integrity check failed.")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise CommandError("Broken references in backup.")
        attachments = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_submittedfile'").fetchone():
            for content, digest in db.execute("SELECT content, sha256 FROM tracker_submittedfile"):
                attachments += 1
                if hashlib.sha256(content).hexdigest() != digest:
                    raise CommandError("Submitted attachment checksum mismatch.")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_resumevariant'").fetchone():
            for content, checksum in db.execute("SELECT content, sha256 FROM tracker_resumevariant"):
                if hashlib.sha256(content).hexdigest() != checksum:
                    raise CommandError("Tailored résumé checksum mismatch.")
            if db.execute("""SELECT 1 FROM tracker_application a JOIN tracker_resumevariant v ON v.id=a.tailored_id
                             WHERE v.application_id != a.id OR v.approved IS NULL""").fetchone():
                raise CommandError("Invalid tailored résumé selection.")
        for png, digest in db.execute("SELECT png, sha256 FROM tracker_adscreenshot"):
            if hashlib.sha256(png).hexdigest() != digest:
                raise CommandError("Archived ad checksum mismatch.")
        for resume, cv, checksums in db.execute("SELECT resume, cv, checksums FROM tracker_careerrelease"):
            expected = json.loads(checksums)
            for key, pdf in (("resume", resume), ("cv", cv)):
                if hashlib.sha256(pdf).hexdigest() != expected.get(key):
                    raise CommandError("Career document checksum mismatch.")
        submitted, receipts, archives = db.execute("""
            SELECT count(*), count(nullif(trim(a.receipt), '')), count(s.id)
            FROM tracker_application a
            LEFT JOIN tracker_adscreenshot s ON s.application_id = a.id
            WHERE a.submitted IS NOT NULL
        """).fetchone()
        return f"{submitted} submitted, {receipts} receipts, {archives} archived screenshots, {attachments} submitted files"


def create_snapshot(source_path, target):
    with closing(readonly(source_path)) as source, closing(sqlite3.connect(target)) as copy:
        # Pin one read snapshot so a concurrent submission cannot skew the comparison.
        source.execute("BEGIN")
        source.execute("SELECT id FROM tracker_application LIMIT 1").fetchone()
        source.backup(copy)
        compare_history(source, copy)
    return verify_snapshot(target)
