"""Keep the first successful public-page capture alongside the frozen application."""
import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import connections, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from PIL import Image

from .models import AdScreenshot, Application

log = logging.getLogger(__name__)
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ad-archive")
MAX_BYTES = 12 * 1024 * 1024


def public_ads(application):
    # Prefer a direct employer posting over a syndicated copy. Never send
    # referral parameters, candidate links, form contents or login cookies.
    candidates = []
    for url in (application.destination, application.snapshot.get("url", "")):
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme != "https":
            continue
        host, path = parts.netloc.lower(), parts.path
        if host in {"jobs.lever.co", "ats.rippling.com"}:
            path = re.sub(r"/apply/?$", "", path)
        elif host not in {"job-boards.greenhouse.io", "job-boards.eu.greenhouse.io", "boards.greenhouse.io",
                          "www.linkedin.com", "www.seek.com.au", "himalayas.app"}:
            continue
        candidate = f"https://{host}{path}"
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def capture(application_id, *, backfilled):
    application = Application.objects.get(pk=application_id, submitted__isnull=False)
    if AdScreenshot.objects.filter(application=application).exists():
        return True
    if not settings.AD_RENDERER:
        return False
    for source in public_ads(application):
        payload = json.dumps({"url": source, "title": application.snapshot["title"]}).encode()
        try:
            request = Request(settings.AD_RENDERER, payload, {"Content-Type": "application/json"})
            with urlopen(request, timeout=45) as response:
                png = response.read(MAX_BYTES + 1)
            if len(png) > MAX_BYTES:
                raise ValueError("Oversize image")
            with Image.open(BytesIO(png), formats=["PNG"]) as image:
                if not (1280 <= image.width <= 2700 and 900 <= image.height <= 24000):
                    raise ValueError("Unexpected dimensions")
                image.verify()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            log.warning("Ad capture failed for opportunity %s: %s", application.job_id, type(exc).__name__)
            continue
        AdScreenshot.objects.get_or_create(application=application, defaults={
            "source": source, "png": png, "sha256": hashlib.sha256(png).hexdigest(), "backfilled": backfilled,
        })
        return True
    return False


def _capture_submitted(pk):
    try:
        capture(pk, backfilled=False)
    except Exception as exc:
        log.error("Could not archive application %s: %s", pk, type(exc).__name__)
    finally:
        connections.close_all()


def schedule_capture(pk):
    if settings.AD_RENDERER:
        transaction.on_commit(lambda: worker.submit(_capture_submitted, pk), robust=True)


@require_GET
@never_cache
def archived_ad(request, pk):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    application = get_object_or_404(Application, job_id=pk, submitted__isnull=False, release__owner=request.user)
    images = AdScreenshot.objects.filter(application=application)
    if request.GET.get("image") in {"view", "download"}:
        image = get_object_or_404(images)
        response = HttpResponse(image.png, content_type="image/png")
        mode = "attachment" if request.GET["image"] == "download" else "inline"
        response["Content-Disposition"] = f'{mode}; filename="job-{pk}-{image.captured:%Y-%m-%d}.png"'
        return response
    return render(request, "tracker/archived_ad.html", {
        "application": application,
        "ad": application.snapshot, "image": images.defer("png").first(),
    })
