import json
import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key

DATA = Path(os.environ.get("JOB_SEARCH_DATA", Path.home() / ".local/share/job-search"))
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
keyfile = DATA / "secret"
if not keyfile.exists():
    with keyfile.open("x") as stream:
        stream.write(get_random_secret_key())
SECRET_KEY = keyfile.read_text()
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
PUBLIC_HOST = os.environ.get("JOB_SEARCH_HOST", "")
AD_RENDERER = os.environ.get("JOB_SEARCH_AD_RENDERER", "")
GOOGLE_CLIENT = json.loads(os.environ.get("JOB_SEARCH_GOOGLE_CLIENT_JSON", "{}")).get("web", {})
GOOGLE_ONLY = os.environ.get("JOB_SEARCH_GOOGLE_ONLY") == "1"
if GOOGLE_CLIENT or GOOGLE_ONLY:
    if not (PUBLIC_HOST and GOOGLE_CLIENT.get("client_id") and GOOGLE_CLIENT.get("client_secret")):
        raise ValueError("Google login requires JOB_SEARCH_HOST and a Google Web application client.")
if os.environ.get("JOB_SEARCH_HOST"):
    ALLOWED_HOSTS.append(os.environ["JOB_SEARCH_HOST"])
    CSRF_TRUSTED_ORIGINS = [f"https://{PUBLIC_HOST}"]
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
ROOT_URLCONF = "tracker.urls"
INSTALLED_APPS = [
    "tracker.admin_site.WorkbenchAdminConfig", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "tracker",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True,
              "DIRS": [Path(__file__).parent / "templates"],
              "OPTIONS": {"context_processors": [
                  "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
                  "django.contrib.messages.context_processors.messages"]}}]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": DATA / "inbox.sqlite3",
                         "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"}}}
STATIC_URL = "/static/"
STATIC_ROOT = DATA / "static"
if PUBLIC_HOST:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }
WHITENOISE_MIMETYPES = {".webmanifest": "application/manifest+json"}
USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
EMAIL_IMPORT_ENABLED = False
LIVE_FEEDS = os.environ.get("JOB_SEARCH_LIVE_FEEDS") == "1"
GREENHOUSE_IMPORT_ENABLED = LIVE_FEEDS
JOBSPY_SITES = tuple(dict.fromkeys(s.strip() for s in os.environ.get(
    "JOB_SEARCH_JOBSPY_SITES", "").split(",") if s.strip()))
if set(JOBSPY_SITES) - {"seek", "linkedin"}:
    raise ValueError("JOB_SEARCH_JOBSPY_SITES accepts seek and linkedin.")
ASHBY_BOARDS = json.loads(os.environ.get("JOB_SEARCH_ASHBY_BOARDS", "{}"))
if not isinstance(ASHBY_BOARDS, dict) or not all(
    slug.isascii() and slug.replace("-", "").isalnum() and isinstance(name, str) and name.strip()
    for slug, name in ASHBY_BOARDS.items()
):
    raise ValueError("JOB_SEARCH_ASHBY_BOARDS must map board slugs to company names.")
# Optional OpenAI-compatible chat completions endpoint. No provider by default.
DRAFT_ENDPOINT = os.environ.get("JOB_SEARCH_DRAFT_ENDPOINT", "")
DRAFT_MODEL = os.environ.get("JOB_SEARCH_DRAFT_MODEL", "")
DRAFT_TOKEN = os.environ.get("JOB_SEARCH_DRAFT_TOKEN", "")
DRAFT_CLAUDE = os.environ.get("JOB_SEARCH_DRAFT_CLAUDE", "")
DRAFT_BRIDGE_KEY = os.environ.get("JOB_SEARCH_DRAFT_BRIDGE_KEY", "")
DRAFT_BRIDGE_OWNER = os.environ.get("JOB_SEARCH_DRAFT_BRIDGE_OWNER", "")
JOB_TITLE_PATTERN = os.environ.get("JOB_TITLE_PATTERN", (
    r"(?i)\b(devops|devsecops|infrastructure engineer|systems? engineer\b|kubernetes|platform\b|"
    r"(?:forward[- ]deployed|ai|artificial intelligence|machine learning|mlops|product|integrations?|cloud|platform)"
    r"(?:[- /]+(?:software|platform|solutions?|implementation|infrastructure|systems?|integration|deployment|automation|operations))*"
    r"[- /]+(?:engineer|architect)|engineer(?:ing)?[, -]+(?:platform|infrastructure|cloud|integrations?|ai\b))"
))
