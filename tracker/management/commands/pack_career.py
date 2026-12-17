"""Run only on the workstation, with the applicant's trusted Git repository."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tracker.career import DOCUMENTS, bundle_evidence


class Command(BaseCommand):
    help = "Build a private import bundle from a reviewed commit of the trusted local resume-cv checkout."

    def add_arguments(self, parser):
        parser.add_argument("--repo", type=Path, default=Path("../resume-cv"))
        parser.add_argument("--commit", required=True)
        parser.add_argument("--output", type=Path)
        parser.add_argument("--projects", help="Optional reviewed project Markdown path in the same commit.")

    def handle(self, repo, commit, output, projects, **options):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args])

        try:
            sha = git("rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}").decode().strip()
            files = {}
            if projects:
                files["projects.md"] = git("show", f"{sha}:{projects}")
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "profile.tex").write_bytes(git("show", f"{sha}:profile.tex"))
                for key in DOCUMENTS:
                    source = git("show", f"{sha}:{key}.src.md")
                    files[f"{key}.md"] = source
                    subprocess.run(["pandoc", "-f", "markdown", "-s", "-V", "papersize:a4",
                                    "-V", "geometry:margin=18mm", "--include-in-header=profile.tex",
                                    "-o", f"{key}.pdf"], cwd=root, input=source, check=True)
                    files[f"{key}.pdf"] = (root / f"{key}.pdf").read_bytes()
        except (OSError, subprocess.CalledProcessError) as exc:
            raise CommandError("Check the checkout, commit, Pandoc and LaTeX installation.") from exc
        facts = bundle_evidence(files)
        if not 1 <= len(facts) <= 200:
            raise CommandError("Expected 1–200 career examples. Check the Markdown layout.")
        hashes = {name: hashlib.sha256(value).hexdigest() for name, value in files.items()}
        path = output or settings.DATA / f"career-{sha[:12]}.zip"
        try:
            with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
                with ZipFile(stream, "w") as bundle:
                    for name, content in files.items():
                        bundle.writestr(name, content)
                    bundle.writestr("manifest.json", json.dumps({"commit": sha, "sha256": hashes}))
        except OSError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{path} · {len(facts)} examples to review")
