"""Drafting previews and a fictional vacancy. No opportunity writes or external forms."""
import json
from types import SimpleNamespace

import requests
from django.conf import settings
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .drafting import (BRIDGE_MODELS, bridge_request, drafting_prompt, draft_letter, generate,
                       letter_evidence, model_context, model_enabled, omit_letter, question_evidence)
from .applications import review_key, reviewed_ad
from .models import Application, CareerRelease, ContactProfile, Opportunity, WritingPreferences


VACANCY = {
    "title": "Cloud Platform Engineer", "company": "Example Systems",
    "description": "Permanent, fully remote in Australia. Build Kubernetes platforms on AWS with Terraform. "
                   "Introduce GitOps and improve the developer experience.",
}
SAMPLE = SimpleNamespace(
    full_name="Alex Example", evidence=[],
    examples="Terraform, AWS | I used Terraform to build repeatable AWS environments for a test team.\n"
             "Kubernetes, GitOps | I moved Kubernetes deployments from manual scripts to a GitOps workflow.",
)


def practice_release(request):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    pk = request.GET.get("release")
    if not pk:
        return SAMPLE
    return get_object_or_404(CareerRelease.objects.defer("resume", "cv"), pk=pk,
                             approved=True, owner=request.user)


@require_GET
def rehearsal(request):
    release = practice_release(request)
    interview_format = None
    if release is not SAMPLE:
        interview_format = ContactProfile.objects.filter(owner=request.user).values_list("interview_format", flat=True).first()
    active = CareerRelease.objects.filter(owner=request.user, approved=True).order_by("-pk").values_list("pk", flat=True).first()
    return render(request, "tracker/rehearsal.html", {
        **admin.site.each_context(request), "title": "Application rehearsal", "ad": VACANCY,
        "active": active, "release": release, "letter": draft_letter(VACANCY, release),
        "interview_format": interview_format,
        "examples": letter_evidence(VACANCY, release), **model_context(request.user),
    })


@require_GET
def drafting_models(request):
    if not (settings.DRAFT_BRIDGE_KEY and request.user.has_perm("tracker.change_opportunity")
            and model_enabled(request.user)):
        raise PermissionDenied
    try:
        response = bridge_request("models")
        if response.status_code != 200:
            raise ValueError
        connected = response.json()["models"]
        if not isinstance(connected, list):
            raise ValueError
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return JsonResponse({"message": "Drafting service unavailable. Templates are available."}, status=503)
    preferred = WritingPreferences.objects.filter(owner=request.user).values_list("preferred_model", flat=True).first()
    return JsonResponse({"models": {k: v for k, v in BRIDGE_MODELS.items() if k in connected},
                         "default": preferred if preferred in connected else settings.DRAFT_MODEL})


@require_POST
def suggest(request, pk=None):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    if pk is None:
        ad, release = VACANCY, practice_release(request)
    elif request.POST.get("review_key"):
        job = get_object_or_404(Opportunity, pk=pk, application__isnull=True,
                                stage__in=["inbox", "earmarked", "preparing"])
        release = CareerRelease.objects.defer("resume", "cv").filter(owner=request.user, approved=True).order_by("-pk").first()
        ad = reviewed_ad(job)
        if not release or review_key(job, release, ad) != request.POST["review_key"]:
            return JsonResponse({"message": "The job or documents changed. Reload to review them."}, status=409)
    else:
        packet = get_object_or_404(Application, job_id=pk, release__owner=request.user,
                                    submitted__isnull=True, uncertain_since__isnull=True, cancelled__isnull=True,
                                   job__stage__in=["inbox", "earmarked", "preparing"])
        ad, release = packet.snapshot, packet.release
    kind = request.POST.get("kind")
    question = request.POST.get("question", "").strip() if kind == "answer" else ""
    limit = request.POST.get("limit") or "1800"
    variant = request.POST.get("variant", "0")
    if (kind not in {"answer", "letter", "short"} or not limit.isascii() or not limit.isdecimal()
            or len(limit) > 5 or not 1 <= int(limit) <= 10000 or len(question) > 1500
            or variant not in {"0", "1", "2"} or (kind == "answer" and not question)):
        return JsonResponse({"message": "Check the question and character limit (1–10,000)."}, status=400)
    if not question and omit_letter(ad):
        return JsonResponse({"message": "The ad appears to exclude cover letters. Check its instructions."})
    facts = question_evidence(question, release) if question else letter_evidence(ad, release)
    if not facts:
        return JsonResponse({"message": "Answer manually. This needs your judgement or has no matching evidence."})
    if request.POST.get("preview") == "yes" or request.POST.get("model") == "yes":
        preferences = None if release is SAMPLE else WritingPreferences.objects.filter(owner=request.user).first()
        options = dict(preferences=preferences, name=release.full_name, variant=int(variant))
        try:
            if request.POST.get("preview") == "yes":
                instructions, context = drafting_prompt(ad, facts, question, int(limit), kind == "short", **options)
                return JsonResponse({"prompt": instructions + "\n\n" + json.dumps(context, ensure_ascii=False, indent=2)})
            text = generate(ad, facts, question, int(limit), short=kind == "short",
                            user=request.user, model=request.POST.get("draft_model", ""), **options)
        except ValueError as exc:
            return JsonResponse({"message": str(exc)}, status=422)
    elif question:
        text = " ".join(fact["sentence"] for fact in facts)
    else:
        facts = facts[:1 if kind == "short" else 2]
        text = draft_letter(ad, release, short=kind == "short")
    if len(text) > int(limit):
        return JsonResponse({"message": f"Draft is {len(text)} characters. Shorten it before use.",
                             "text": text, "evidence": facts, "over": True})
    return JsonResponse({"text": text, "evidence": facts})
