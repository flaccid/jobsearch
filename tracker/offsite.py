"""Encrypt a finished backup for an explicit rclone remote, or recover it offline."""
import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from django.core.management.base import CommandError

from .backup import digest, verify_snapshot


def run(*args):
    # Provider diagnostics can contain credentials, paths or signed URLs.
    try:
        subprocess.run(args, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError as exc:
        raise CommandError(f"{args[0]} {args[1]} failed (exit {exc.returncode}).") from None


def download(remote, checksum, target):
    if not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise CommandError("Expected the SHA-256 from the trusted upload record.")
    run("rclone", "copyto", f"{remote}/{checksum}.age", target)
    if digest(target) != checksum:
        raise CommandError("Downloaded ciphertext does not match the upload record.")


def upload(snapshot, recipient, remote):
    if not re.fullmatch(r"age1[a-z0-9]{58}", recipient):
        raise CommandError("Supply a public age X25519 recipient.")
    if not snapshot.name.startswith("inbox-") or snapshot.suffix != ".sqlite3":
        raise CommandError("Use a completed backup, not the live database.")
    with tempfile.TemporaryDirectory() as tmp:
        # Verify the exact bytes that will be encrypted, even during local pruning.
        source = Path(tmp) / "snapshot"
        shutil.copyfile(snapshot, source)
        summary = verify_snapshot(source)
        encrypted = Path(tmp) / "snapshot.age"
        run("age", "--encrypt", "-r", recipient, "-o", encrypted, source)
        checksum = digest(encrypted)
        run("rclone", "copyto", "--immutable", encrypted, f"{remote}/{checksum}.age")
        download(remote, checksum, Path(tmp) / "roundtrip.age")
        print(f"Verified upload: {summary}")
        print(checksum)


def recover(remote, checksum, identity, output):
    if output.exists() or output.is_symlink():
        raise CommandError("Choose a new output filename.")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        encrypted = Path(tmp) / "snapshot.age"
        download(remote, checksum, encrypted)
        restored = Path(tmp) / "snapshot"
        run("age", "--decrypt", "-i", identity, "-o", restored, encrypted)
        summary = verify_snapshot(restored)
        restored.chmod(0o600)
        os.link(restored, output)  # Publish only verified bytes; never replace a file.
        print(f"Verified recovery: {summary}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    send = modes.add_parser("upload")
    send.add_argument("snapshot", type=Path)
    send.add_argument("--recipient", required=True)
    restore = modes.add_parser("recover")
    restore.add_argument("checksum")
    restore.add_argument("--identity", type=Path, required=True)
    restore.add_argument("--output", type=Path, required=True)
    for mode in (send, restore):
        mode.add_argument("--remote", required=True, help="Configured rclone remote and prefix, e.g. vault:jobsearch/daily")
    args = parser.parse_args()
    if not re.fullmatch(r"[\w-]+:[\w.-]+(?:/[\w.-]+)*", args.remote) or any(
            part in (".", "..") for part in args.remote.split(":")[1].split("/")):
        parser.error("Use a named rclone remote with a dedicated path.")
    try:
        if args.action == "upload":
            upload(args.snapshot, args.recipient, args.remote)
        else:
            recover(args.remote, args.checksum, args.identity, args.output)
    except (CommandError, OSError, ValueError, sqlite3.Error, KeyError) as exc:
        parser.exit(1, f"{exc if isinstance(exc, CommandError) else type(exc).__name__ + ': backup operation failed.'}\n")


if __name__ == "__main__":
    main()
