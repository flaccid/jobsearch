from secrets import token_urlsafe
import time
import re
import io
from pathlib import Path
from zipfile import ZipFile

import requests
from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .alerts import job_link
from .ingestion import ingest
from .models import Opportunity
from .qualification import IMPORTABLE, RESULTS, assess_post, deadline, fetch_post


class PostingURL(forms.Form):
    url = forms.URLField(label="Job posting URL", max_length=2000, assume_scheme="https",
                         help_text="Paste a LinkedIn or SEEK Australia job link.")

    def clean_url(self):
        identity = job_link(self.cleaned_data["url"])
        if not identity:
            raise forms.ValidationError("Use a direct LinkedIn or SEEK Australia job posting URL.")
        return identity[2]


class PostingDetails(PostingURL):
    title = forms.CharField(max_length=300)
    company = forms.CharField(max_length=200, required=False)
    location = forms.CharField(max_length=500, required=False, help_text="Job location, if shown. Australian hiring eligibility is checked before import.")
    job_type = forms.CharField(label="Employment type", required=False, max_length=150)
    posted = forms.DateField(label="Date posted (if shown)", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    description = forms.CharField(max_length=100000, widget=forms.Textarea,
                                  help_text="Paste the ad text, including remote and employment terms.")


def capture_extension(request):
    if not request.user.has_perm("tracker.add_opportunity"):
        raise PermissionDenied
    archive = io.BytesIO()
    with ZipFile(archive, "w") as bundle:
        for name in ("manifest.json", "capture.js", "deliver.js", "options.html", "config.js"):
            bundle.write(Path(__file__).with_name("browser_capture") / name, name)
    archive.seek(0)
    return FileResponse(archive, as_attachment=True, filename="jobsearch-qualify.zip")


def existing(identity):
    provider, job_id, url = identity
    return Opportunity.objects.filter(Q(url=url) | Q(listings__external_id=job_id,
        listings__board__in=[f"{method}:{provider}" for method in ("qualify", "alert", "jobspy")])).first()


@require_http_methods(["GET", "POST"])
def qualify(request):
    if not request.user.has_perms(("tracker.add_opportunity", "tracker.view_opportunity")):
        raise PermissionDenied
    context = {**admin.site.each_context(request), "title": "Qualify a job posting"}
    action = request.POST.get("action")
    if action == "import":
        token = request.POST.get("token")
        previews = request.session.get("qualify_previews", {})
        saved = previews.get(token)
        if saved and time.time() < saved["expires"]:
            identity = job_link(saved["fields"]["url"])
            with transaction.atomic():
                job = existing(identity)
                if job is None:
                    ingest(f"qualify:{identity[0]}", identity[1], saved["fields"], initial_stage=saved["stage"],
                           expires_at=deadline(saved.get("valid_through")))
                    job = existing(identity)
                    context["created"] = True
            context["job"] = job
            del previews[token]
            request.session["qualify_previews"] = previews
        else:
            context["error"] = "That preview is no longer current. Qualify the posting again."
    if request.method == "GET" and request.GET.get("capture") == "unreadable":
        context["error"] = "Open an individual SEEK Australia or LinkedIn job and click Qualifier again."
    capture = request.method == "GET" and request.GET.get("capture") not in (None, "unreadable")
    context["capture"] = capture
    form_type = PostingDetails if action == "paste" or capture else PostingURL
    form = form_type(request.POST if action in ("analyse", "paste") else None)
    fallback_id = request.GET.get("linkedin_job", "")
    if request.method == "GET" and not capture and re.fullmatch(r"[0-9]{1,20}", fallback_id):
        form = PostingURL(initial={"url": f"https://www.linkedin.com/jobs/view/{fallback_id}/"})
        context["url_fallback"] = True
    if form.is_bound and form.is_valid():
        identity = job_link(form.cleaned_data["url"])
        context["job"] = existing(identity)
        if not context["job"]:
            if action == "analyse" and identity[0] == "linkedin" and request.POST.get("browser_capture") == "enabled":
                return redirect(identity[2])
            try:
                if action == "paste":
                    row = dict(form.cleaned_data)
                    row["posted"] = row["posted"].isoformat() if row["posted"] else ""
                else:
                    row = fetch_post(identity)
                outcome, blockers, reminders = assess_post(row)
                fields = {key: row[key] for key in ("title", "company", "location", "description")}
                fields["url"] = identity[2]
                if row.get("job_type"):
                    fields["description"] = f"Employment type: {row['job_type']}\n\n{fields['description']}"
                context.update(result=RESULTS[outcome], blockers=blockers, reminders=reminders, fields=fields, posted=row.get("posted"))
                if outcome in IMPORTABLE:
                    token = token_urlsafe()
                    end = deadline(row.get("expires"))
                    expires = time.time() + 1800
                    # Opening the next job must not invalidate another tab's preview.
                    now = time.time()
                    active = [(key, value) for key, value in request.session.get("qualify_previews", {}).items()
                              if value["expires"] > now]
                    previews = dict(active[-19:])
                    previews[token] = dict(
                        fields=fields, stage=outcome, valid_through=row.get("expires"),
                        expires=min(expires, end.timestamp()) if end else expires)
                    request.session["qualify_previews"] = previews
                    context["token"] = token
            except (requests.RequestException, ValueError) as exc:
                context["error"] = (str(exc) if isinstance(exc, ValueError) else "The board did not respond.")
                if identity[0] == "linkedin":
                    context["blocked_url"] = identity[2]
                form = PostingDetails(initial={"url": identity[2]})
    context.update(form=form, paste=isinstance(form, PostingDetails))
    return render(request, "tracker/qualify.html", context)
