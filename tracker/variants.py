"""Private, job-specific PDF review. Never edit or activate a career release."""
import hashlib
from difflib import unified_diff
from io import BytesIO

from django.contrib import admin
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from pypdf import PdfReader

from .applications import archive_packet, get_job, review_key, reviewed_ad
from .career import MAX_PDF, valid_pdf
from .models import Application, ResumeVariant


def lines(content):
    reader = PdfReader(BytesIO(content), strict=True)
    if len(reader.pages) > 30:
        raise ValueError
    text = "\n".join(page.extract_text() for page in reader.pages)
    if not text.strip() or len(text) > 100000:
        raise ValueError
    return text.splitlines()


@require_GET
def preview_variant(request, pk, variant):
    job = get_job(request, pk)
    item = get_object_or_404(ResumeVariant, pk=variant, application__job=job, application__release__owner=request.user)
    response = HttpResponse(item.content, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="resume.pdf"'
    return response


@require_POST
@transaction.atomic
def tailor(request, pk):
    job = get_job(request, pk)
    draft = get_object_or_404(Application, job=job, release__owner=request.user)
    if (draft.submitted or draft.cancelled or draft.uncertain_since or job.expired or
            job.stage not in {"inbox", "earmarked", "preparing"} or request.POST.get("version") != str(draft.version)):
        return HttpResponse("Draft unavailable or changed. Reload before continuing.", status=409)
    action = request.POST.get("action")
    if action == "compare":
        upload = request.FILES.get("resume")
        content = upload.read(MAX_PDF + 1) if upload else b""
        if not valid_pdf(content) or content == draft.release.resume:
            return HttpResponse("Choose a different résumé PDF up to 5 MiB.", status=400)
        try:
            original, updated = lines(draft.release.resume), lines(content)
        except Exception:
            return HttpResponse("Cannot compare PDFs. Use selectable text and at most 30 pages.", status=400)
        diff = "\n".join(unified_diff(original, updated, "Master", "Tailored", lineterm=""))
        draft.variants.filter(approved=None).delete()
        item = draft.variants.create(content=content, sha256=hashlib.sha256(content).hexdigest(), version=draft.version)
        return render(request, "tracker/variant.html", {
            **admin.site.each_context(request), "title": f"Compare résumé · {job}",
            "draft": draft, "variant": item, "diff": diff,
            "review_key": review_key(job, draft.release, reviewed_ad(job)),
        })
    if action == "discard":
        draft.variants.filter(approved=None, sha256=request.POST.get("checksum")).delete()
        return redirect("application", pk=pk)
    if action == "approve":
        item = draft.variants.filter(approved=None, version=draft.version, sha256=request.POST.get("checksum")).first()
        if (not item or not request.POST.get("reviewed") or hashlib.sha256(item.content).hexdigest() != item.sha256
                or request.POST.get("review_key") != review_key(job, draft.release, reviewed_ad(job))):
            return HttpResponse("Compare the current résumé again.", status=409)
        item.approved = timezone.now()
        item.save(update_fields=["approved"])
    elif action == "master" and draft.tailored_id:
        item = None
    else:
        return HttpResponse("Choose a résumé to review.", status=400)
    archive_packet(draft, "Tailored résumé approved" if item else "Master résumé restored")
    draft.tailored = item
    draft.document = "resume"
    draft.save(update_fields=["document", "tailored", "version"])
    return redirect("application", pk=pk)
