"""Build Chromium archives from committed files, without editing the checkout."""

import argparse
import json
import re
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def version_from_tag(tag):
    number = r"(?:0|[1-9][0-9]*)"
    if not re.fullmatch(rf"v{number}\.{number}\.{number}", tag):
        raise argparse.ArgumentTypeError("expected vMAJOR.MINOR.PATCH without leading zeros")
    if len(tag[1:]) > 128:
        raise argparse.ArgumentTypeError("Docker tags cannot exceed 128 characters")
    return tag[1:]


def git(*args):
    return subprocess.check_output(["git", *args])


def package(source, name, version, output):
    tree = f"HEAD:tracker/{source}"
    files = git("ls-tree", "-r", "--name-only", tree).decode().splitlines()
    manifest = json.loads(git("show", f"{tree}/manifest.json"))
    # The two extensions have independent numeric versions, including releases
    # newer than the app's. Show both without downgrading Chromium's version.
    manifest["version_name"] = f"{manifest['version']} (JobSearch {version})"
    path = output / f"jobsearch-{name}-{version}.zip"
    with ZipFile(path, "w") as archive:
        for file in files:
            data = git("show", f"{tree}/{file}")
            if file == "manifest.json":
                data = (json.dumps(manifest, indent=2) + "\n").encode()
            archive.writestr(ZipInfo(file), data, compress_type=ZIP_DEFLATED)
        for file in ("LICENSE", "NOTICE"):
            archive.writestr(ZipInfo(file), git("show", f"HEAD:{file}"), compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", metavar="tag", type=version_from_tag)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    package("apply_extension", "review", args.version, args.output)
    package("browser_capture", "qualifier", args.version, args.output)
