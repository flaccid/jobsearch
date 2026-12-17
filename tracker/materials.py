from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from .career import first_person, read_bundle
from .models import CareerRelease


def releases(request):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    return CareerRelease.objects.filter(owner=request.user).defer("resume", "cv")


class BundleForm(forms.Form):
    bundle = forms.FileField(label="Materials ZIP", widget=forms.FileInput(attrs={"accept": ".zip"}))

    def clean_bundle(self):
        try:
            return read_bundle(self.cleaned_data["bundle"])
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc


@require_http_methods(["GET", "POST"])
def materials(request):
    owned = releases(request)
    form = BundleForm(request.POST, request.FILES) if request.method == "POST" else BundleForm()
    if form.is_valid():
        data = form.cleaned_data["bundle"]
        previous = owned.filter(checksums=data["checksums"], source_commit=data["source_commit"]).first()
        if previous:
            return redirect("review_release", previous.pk)
        release = CareerRelease.objects.create(owner=request.user, approved=False, **data)
        return redirect("review_release", release.pk)
    return render(request, "tracker/materials.html", {
        **admin.site.each_context(request), "title": "Application materials", "form": form,
        "current": owned.filter(approved=True).order_by("-pk").first(),
        "pending": owned.filter(approved=False).order_by("-pk"),
    })


@require_http_methods(["GET", "POST"])
@transaction.atomic
def review_release(request, pk):
    owned = releases(request)
    release = get_object_or_404(owned, pk=pk)
    if request.method == "POST" and release.approved:
        return HttpResponse("Already reviewed.", status=409)
    rows = []
    selected = []
    errors = []
    for fact in release.evidence:
        document = fact.get("document", "CV")
        key = str(fact["line"]) if document == "CV" else f"{document}-{fact['line']}"
        keywords = request.POST.get(f"tags-{key}", ", ".join(fact["tags"]))
        text = request.POST.get(f"text-{key}", fact.get("sentence", first_person(fact["fact"]))).strip()
        tags = [tag.strip() for tag in keywords.split(",") if tag.strip()]
        include = key in request.POST.getlist("include") if request.method == "POST" else bool(tags)
        rows.append({**fact, "key": key, "document": document, "keywords": keywords, "text": text, "include": include})
        if include:
            if (not tags or not text or "|" in keywords + text or len(text.splitlines()) != 1
                    or len(keywords.splitlines()) != 1 or len(keywords) > 300 or len(text) > 1000):
                errors.append(f"Check keywords and the sentence on {document} line {fact['line']}. Use one line without pipes.")
            selected.append({**fact, "tags": tags, "sentence": text})
    if request.method == "POST":
        if request.POST.get("action") == "discard":
            release.delete()
            return redirect("materials")
        if not selected or request.POST.get("action") != "approve":
            errors.append("Choose at least one example to approve.")
        if owned.filter(approved=True, pk__gt=pk).exists():
            errors.append("A newer release is already active.")
        if not errors:
            release.evidence = selected
            release.examples = "\n".join(f"{','.join(f['tags'])} | {f['sentence']}" for f in selected)
            release.approved = True
            release.save(update_fields=["examples", "evidence", "approved"])
            messages.success(request, "Materials approved for future drafts.")
            return redirect("materials")
    return render(request, "tracker/materials.html", {
        **admin.site.each_context(request), "title": "Review career evidence", "release": release,
        "rows": rows, "errors": errors,
    })


@require_GET
def preview_document(request, pk, kind):
    release = get_object_or_404(releases(request), pk=pk)
    if kind not in {"cv", "resume"}:
        return HttpResponse(status=404)
    response = HttpResponse(getattr(release, kind), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{kind}.pdf"'
    return response
