"""Install only the pinned official Linux amd64 CLI executables."""
import base64
import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile
from urllib.request import urlopen


PACKAGES = {
    "claude": (
        "@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-2.1.347.tgz",
        "13ZShVMwoWtibYvT+gl3wEDTiwkFo1sVYtXRWNKirgxkgtxa298K0ycR2L200qy3SGQpaYur4+D7V2FqAKfmSQ==",
        "package/claude",
    ),
    "codex": (
        "@openai/codex/-/codex-0.177.4-linux-x64.tgz",
        "DRvCCqRt4krDATyxcEYVHHniCshGkSlDOAyZXp0APe1y9F3ZFlDnNKZSnGVtQVUPhjR/h5t4GeT8jCp/kUnfFw==",
        "package/vendor/x86_64-unknown-linux-musl/bin/codex",
    ),
}

for name, (package, digest, member) in PACKAGES.items():
    target = Path("/tools") / name
    with tempfile.TemporaryFile() as archive:
        with urlopen("https://registry.npmjs.org/" + package, timeout=90) as response:
            shutil.copyfileobj(response, archive)
        archive.seek(0)
        if hashlib.file_digest(archive, "sha512").digest() != base64.b64decode(digest):
            raise SystemExit("Package integrity check failed")
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r:gz") as tar, target.open("wb") as dest:
            shutil.copyfileobj(tar.extractfile(member), dest)
        target.chmod(0o755)
