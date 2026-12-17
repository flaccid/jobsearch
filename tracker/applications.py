"""Prepare a private application packet. Delivery is manual."""
import hashlib
import json
import re
from datetime import timedelta
from urllib.parse import urlsplit
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .ad_archive import schedule_capture
from .career import valid_pdf
from .documents import ArchiveForm, letter_docx
from .drafting import draft_letter, letter_evidence, model_context, omit_letter
from .matching import destination_conflict, destination_host, prefill_portal, related_jobs, requisition
from .models import Application, CareerRelease, ContactProfile, HandoffIssue, Opportunity, SavedAnswer, SubmittedFile
from .packet_checks import packet_checks
from .screening import Questions, needs_review, reusable_key


class MaterialsForm(forms.Form):
    full_name = forms.CharField(max_length=150)
    source_commit = forms.RegexField(r"^[0-9a-fA-F]{7,40}$", label="Reviewed resume-cv commit",
                                     help_text="Use the Git hash for the PDFs you built.")
    resume = forms.FileField(label="Résumé PDF")
    cv = forms.FileField(label="Full CV PDF")
    examples = forms.CharField(
        max_length=15000, widget=forms.Textarea(attrs={"rows": 7}),
        label="Approved career examples",
        help_text="One per line: comma-separated keywords | a complete first-person sentence from your experience. "
                  "Only the sentence goes into the letter.")

    def clean_examples(self):
        lines = [line.strip() for line in self.cleaned_data["examples"].splitlines() if line.strip()]
        for line in lines:
            tags, _, text = line.partition("|")
            if not text.strip() or not all(tag.strip() for tag in tags.split(",")):
                raise forms.ValidationError("Use keywords | sentence on each line.")
        return "\n".join(lines)

    def clean(self):
        data = super().clean()
        for key in ("resume", "cv"):
            if key not in data:
                continue
            content = data[key].read(5 * 1024 * 1024 + 1)
            if not valid_pdf(content):
                self.add_error(key, "Choose a PDF up to 5 MiB.")
            else:
                data[key] = content
        return data


class DraftForm(forms.ModelForm):
    destination = forms.URLField(assume_scheme="https", max_length=2000, label="Application URL",
                                 help_text="Replace the listing URL if the ad sends you to another portal.")

    class Meta:
        model = Application
        fields = ("destination", "document", "letter", "answers")
        labels = {"letter": "Cover letter (leave blank to omit)", "answers": "Additional free-text answers"}
        widgets = {"letter": forms.Textarea(attrs={"rows": 15}), "answers": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        data = self.data if any(key.startswith("questions-") for key in self.data) else None
        self.questions = Questions(data, prefix="questions", initial=self.instance.questions)
        for question in self.questions:
            question.pending = bool(question.initial and needs_review(question.initial))

    def clean(self):
        data = super().clean()
        if self.questions.is_bound:
            if not self.questions.is_valid():
                raise forms.ValidationError("Check the screening questions below.")
            self.instance.questions = self.questions.rows
        return data

    def clean_destination(self):
        url = self.cleaned_data["destination"]
        if not url.startswith(("http://", "https://")):
            raise forms.ValidationError("Use an HTTP or HTTPS application link.")
        return url


GREENHOUSE_LINK = re.compile(
    r"""(?:^|[\s(<\["'])https://my\.greenhouse\.(?:io|com)/applications/([0-9]{1,20})/?"""
    r"""(?=[?#]|\s|$|[)>\]"']|[.,;:!](?:\s|$))""", re.IGNORECASE)


class SubmissionForm(ArchiveForm):
    receipt = forms.CharField(label="Confirmation or reference", required=False, max_length=2000,
                              help_text="Include a My Greenhouse application URL to link tracking automatically.")
    follow_up = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}),
                                help_text="In-app reminder. Clear to skip.")
    email_to = forms.EmailField(required=False, label="Recipient if sent by email",
                                help_text="Leave blank for portal submissions. Sending does not confirm delivery.")
    confirmed = forms.BooleanField(label="I submitted this application on the employer or job site or sent it by email.")


class DeliveryForm(forms.Form):
    outcome = forms.ChoiceField(choices=[("delivered", "Delivery confirmed"), ("bounced", "Bounced")])
    evidence = forms.CharField(max_length=1000, label="Delivery notice, bounce or employer reply reference",
                               help_text="Record evidence from your mailbox. A Sent folder entry alone is not confirmation.")


class PortalChanges(forms.Form):
    final_document = forms.ChoiceField(required=False, label="Document sent", choices=[
        ("", "As saved"), ("resume", "Résumé"), ("cv", "CV")])
    replace_letter = forms.BooleanField(required=False, label="Replace the saved letter (blank means omitted)")
    final_letter = forms.CharField(required=False, label="Letter sent", widget=forms.Textarea(attrs={"rows": 4}))
    replace_answers = forms.BooleanField(required=False, label="Replace all saved screening answers with the text below")
    final_answers = forms.CharField(required=False, label="Questions and answers sent", widget=forms.Textarea(attrs={"rows": 4}))

    def clean(self):
        data = super().clean()
        for field in ("letter", "answers"):
            if data.get("final_" + field) and not data.get("replace_" + field):
                self.add_error("final_" + field, "Tick the replacement option to record these changes.")
        return data


class TrackingForm(forms.Form):
    greenhouse_id = forms.RegexField(r"\A(?:https://my\.greenhouse\.(?:io|com)/applications/)?[0-9]{1,20}/?\Z",
                                     label="My Greenhouse application link or ID", required=False,
                                     help_text="Use your personal application page, not the public job ad.")
    portal_status = forms.ChoiceField(label="Greenhouse status", choices=[("", "Not checked"), *Application.STATUS],
                                      required=False)
    follow_up = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}),
                                help_text="Leave blank to turn off the reminder.")

    def clean_greenhouse_id(self):
        return self.cleaned_data["greenhouse_id"].rstrip("/").split("/")[-1]


def is_greenhouse(url):
    return urlsplit(url).netloc in {"boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"}


def snapshot(job):
    return {field: getattr(job, field) for field in ("title", "company", "url", "location", "description")}


def reviewed_ad(job):
    sources = job.listings.values("board", "external_id").annotate(revision_id=Max("revisions__pk")).order_by("pk")
    return {**snapshot(job), "sources": list(sources)}


def review_key(job, release, ad):
    data = [job.pk, release.pk, ad]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def get_job(request, pk):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    return get_object_or_404(Opportunity.objects.with_source_link(), pk=pk)


def archive_packet(draft, reason):
    # The bound ModelForm may already have changed the in-memory instance.
    packet = Application.objects.values("destination", "document", "letter", "answers", "questions",
                                        "receipt", "portal_status").get(pk=draft.pk)
    packet["checksum"] = draft.checksum(packet["document"])
    if draft.tailored_id and packet["document"] == "resume":
        packet["variant"] = draft.tailored_id
    packet["state"] = ("Recorded" if draft.submitted else "Cancelled" if draft.cancelled else
                       "Verify submission" if draft.uncertain_since else "Draft")
    draft.history.create(version=draft.version, packet=packet, reason=reason)
    draft.version += 1


def remember_answers(form, draft, user):
    for key, answer in getattr(form.questions, "remember", {}).items():
        SavedAnswer.objects.update_or_create(owner=user, question=key, defaults={
            "source": draft, "source_version": draft.version, "answer": answer,
        })


def page(request, job, **context):
    if context.get("draft"):
        context["pending_questions"] = [q for q in context["draft"].questions if needs_review(q)]
    if context.get("editable"):
        context["related_jobs"] = related_jobs(job, request.user)
        if not context["draft"].uncertain_since:
            candidates = [(question, reusable_key(question.initial)) for question in context["form"].questions
                          if not question.initial.get("answer")]
            keys = {key for _, key in candidates if key}
            bank = {item.question: item for item in SavedAnswer.objects.filter(owner=request.user, question__in=keys)}
            for question, key in candidates:
                question.suggestion = bank.get(key)
        profile = ContactProfile.objects.filter(owner=request.user).first()
        if profile:
            context["application_defaults"] = profile.application_defaults()
    return render(request, "tracker/application.html", {
        **admin.site.each_context(request), "job": job, "title": f"Application · {job}", **context,
    })


@require_http_methods(["GET", "POST"])
def career_release(request, pk):
    job = get_job(request, pk)
    form = MaterialsForm(request.POST if request.method == "POST" else None, request.FILES)
    if form.is_valid():
        data = form.cleaned_data
        checksums = {key: hashlib.sha256(data[key]).hexdigest() for key in ("resume", "cv")}
        CareerRelease.objects.create(owner=request.user, checksums=checksums, **data)
        return redirect("application", pk=pk)
    return page(request, job, materials=form)


@require_http_methods(["GET", "POST"])
@transaction.atomic
def application(request, pk):
    job = get_job(request, pk)
    draft = Application.objects.filter(job=job).first()
    if draft and draft.release.owner_id != request.user.pk:
        raise PermissionDenied
    if job.expired and not draft:
        return HttpResponse("This vacancy has expired. Return to Opportunities to review its history.", status=409)
    open_job = job.stage in {"inbox", "earmarked", "preparing"}
    editable = open_job and not (draft and (draft.submitted or draft.cancelled))
    action = request.POST.get("action") if request.method == "POST" else None
    tracking = None
    dashboard = None
    observed = ""
    delivery = None
    if draft and draft.submitted:
        if draft.email_events:
            delivery = DeliveryForm(request.POST if action == "delivery" else None)
            if action == "delivery":
                if request.POST.get("version") != str(draft.version):
                    return HttpResponse("Reload before recording delivery.", status=409)
                if delivery.is_valid():
                    archive_packet(draft, "Email delivery updated")
                    draft.email_events.append({**delivery.cleaned_data, "recorded": timezone.now().isoformat()})
                    draft.save(update_fields=["email_events", "version"])
                    return redirect("application", pk=pk)
                action = None
        if draft.greenhouse_id or is_greenhouse(draft.destination):
            dashboard = {"company": draft.snapshot["company"], "title": draft.snapshot["title"],
                         "applicationId": draft.greenhouse_id,
                         "version": draft.version, "url": draft.destination}
            if request.GET.get("version") == str(draft.version) and request.GET.get("status") in dict(Application.STATUS):
                observed = request.GET["status"]
        tracking = TrackingForm(request.POST if action == "track" else None, initial={
            "greenhouse_id": draft.greenhouse_id,
            "follow_up": job.follow_up, "portal_status": observed or draft.portal_status,
        })
        if not dashboard:
            del tracking.fields["portal_status"]
            del tracking.fields["greenhouse_id"]
        if action == "track":
            if request.POST.get("version") != str(draft.version):
                return HttpResponse("Reload before updating tracking.", status=409)
            if tracking.is_valid():
                if dashboard:
                    if "greenhouse_id" in request.POST:
                        draft.greenhouse_id = tracking.cleaned_data["greenhouse_id"]
                    draft.portal_status = tracking.cleaned_data["portal_status"]
                    draft.portal_checked = timezone.now() if draft.portal_status else None
                job.follow_up = tracking.cleaned_data["follow_up"]
                job.save(update_fields=["follow_up"])
                archive_packet(draft, "Tracking updated")
                draft.save(update_fields=["greenhouse_id", "portal_status", "portal_checked", "version"])
                admin.site.get_model_admin(Opportunity).log_change(request, job, "Tracking updated.")
                messages.success(request, "Tracking updated. Opportunity stage unchanged.")
                return redirect("application", pk=pk)
            action = None
    uncertain = bool(draft and draft.uncertain_since)
    if action in {"cancel", "restore"}:
        if (not draft or not open_job or draft.submitted or uncertain or
                bool(draft.cancelled) != (action == "restore") or request.POST.get("version") != str(draft.version)):
            return HttpResponse("This draft is unavailable. Reload before continuing.", status=409)
        cancelling = action == "cancel"
        message = "Draft cancelled" if cancelling else "Draft restored"
        archive_packet(draft, message)
        draft.cancelled = timezone.now() if cancelling else None
        draft.save(update_fields=["cancelled", "version"])
        if not cancelling:
            job.stage = "preparing"
        elif job.stage == "preparing":
            job.stage = "inbox" if draft.snapshot.get("previous_stage") == "inbox" else "earmarked"
        job.save(update_fields=["stage"])
        admin.site.get_model_admin(Opportunity).log_change(request, job, message)
        return redirect("application", pk=pk)
    allowed = {"record", "resume"} if uncertain else {"start", "confirm", "save", "record", "verify", "issue"}
    if request.method == "POST" and not (tracking and tracking.is_bound or delivery and delivery.is_bound) and (not editable or action not in allowed):
        return HttpResponse("Application unavailable for editing.", status=409)
    if not draft:
        if not editable or action not in {None, "start", "confirm"}:
            return HttpResponse("Review the opportunity stage first.", status=409)
        release = CareerRelease.objects.filter(owner=request.user, approved=True).order_by("-pk").first()
        if not release and action is None:
            return page(request, job, release=release)
        if action and (not release or request.POST.get("release") != str(release.pk) or not request.POST.get("available")):
            return HttpResponse("Review the current documents and confirm availability.", status=409)
        ad = reviewed_ad(job)
        key = review_key(job, release, ad)
        if action == "confirm" and request.POST.get("review_key") != key:
            return HttpResponse("The vacancy changed. Reload and review the current ad.", status=409)
        draft = Application(job=job, release=release, snapshot=ad, letter=draft_letter(ad, release),
                            destination=job.url if job.url.startswith(("https://", "http://")) else "")
        form = DraftForm(request.POST if action == "confirm" else None, instance=draft)
        if action is None or (action == "confirm" and not form.is_valid()):
            return page(request, job, release=release, draft=draft, form=form, review_key=key,
                        checks=packet_checks(draft),
                        editable=True, examples=letter_evidence(ad, release), omit_letter=omit_letter(ad),
                        **model_context(request.user))
        draft.snapshot["previous_stage"] = job.stage
        draft.save()
        remember_answers(form, draft, request.user)
        job.stage = "preparing"
        job.save(update_fields=["stage"])
        admin.site.get_model_admin(Opportunity).log_change(request, job, "Preparing Application: created draft.")
        if action == "confirm":
            messages.success(request, "Application saved. Complete submission on the employer’s site.")
        return redirect("application", pk=pk)

    if action == "confirm":
        return HttpResponse("A draft already exists. Reload to review the saved packet.", status=409)
    if action == "start":
        return redirect("application", pk=pk)
    if action and request.POST.get("version") != str(draft.version):
        return HttpResponse("This application changed in another tab. Reload before continuing.", status=409)
    if action == "issue":
        kind = request.POST.get("kind")
        if not draft.destination or kind not in dict(HandoffIssue.KINDS):
            return HttpResponse("Choose a valid handoff issue.", status=400)
        draft.handoff_issues.get_or_create(version=draft.version, kind=kind,
                                           defaults={"host": destination_host(draft.destination)})
        messages.success(request, "Issue recorded privately. See My outcomes by destination on Home.")
        return redirect("application", pk=pk)
    if action in {"verify", "resume"}:
        if not draft.destination or (action == "resume" and not request.POST.get("checked")):
            return HttpResponse("Check the application status before continuing.", status=409)
        archive_packet(draft, "Verification requested" if action == "verify" else "Non-receipt confirmed")
        draft.uncertain_since = timezone.now() if action == "verify" else None
        draft.save(update_fields=["uncertain_since", "version"])
        message = "Verify submission before retrying." if action == "verify" else "Verified not submitted; resumed draft."
        admin.site.get_model_admin(Opportunity).log_change(request, job, message)
        return redirect("application", pk=pk)
    changed = any(draft.snapshot[k] != value for k, value in snapshot(job).items())
    conflict = destination_conflict(draft.snapshot["url"], draft.destination)
    form = DraftForm(request.POST if action == "save" else None, instance=draft)
    detected = (request.GET.get("detected") == "1" and request.GET.get("version") == str(draft.version)
                and editable and not changed)
    default_follow_up = job.follow_up or timezone.localdate() + timedelta(days=7)
    record = SubmissionForm(request.POST if action == "record" else None, request.FILES or None, initial={
        "follow_up": default_follow_up,
        "receipt": "Submission confirmed on employer site" if detected else "",
    })
    portal_changes = PortalChanges(request.POST if action == "record" else None)
    if draft.tailored_id:
        portal_changes.fields["final_document"].choices = [
            ("", "As saved"), ("resume", "Tailored résumé"), ("master", "Master résumé"), ("cv", "CV")]
    if action == "save":
        if form.is_valid():
            archive_packet(draft, "Draft edited")
            form.save()
            remember_answers(form, draft, request.user)
            messages.success(request, "Draft saved. Nothing has been sent.")
            return redirect("application", pk=pk)
        draft.refresh_from_db()
    if action == "record" and record.is_valid() and portal_changes.is_valid():
        if not draft.destination or (changed and not request.POST.get("reviewed_change")):
            return HttpResponse("Check the destination and changed listing before recording.", status=409)
        final = portal_changes.cleaned_data
        if final["final_document"] or final["replace_letter"] or final["replace_answers"]:
            archive_packet(draft, "Portal edits recorded")
            if final["final_document"] == "master":
                draft.tailored = None
                draft.document = "resume"
            else:
                draft.document = final["final_document"] or draft.document
            if final["replace_letter"]:
                draft.letter = final["final_letter"]
            if final["replace_answers"]:
                draft.answers = final["final_answers"]
                draft.questions = []
        draft.variants.filter(approved=None).delete()
        draft.submitted = timezone.now()
        if record.cleaned_data["email_to"]:
            draft.email_events = [{"outcome": "sent", "recorded": draft.submitted.isoformat(),
                                   "recipient": record.cleaned_data["email_to"]}]
        draft.receipt = record.cleaned_data["receipt"]
        ids = set(GREENHOUSE_LINK.findall(draft.receipt))
        if ids and not draft.greenhouse_id:
            if len(ids) == 1 and not Application.objects.filter(
                release__owner=request.user, greenhouse_id__in=ids
            ).exists():
                draft.greenhouse_id = ids.pop()
                messages.success(request, "My Greenhouse application linked.")
            else:
                messages.warning(request, "Submission recorded. Check the reference: multiple application IDs "
                                          "or an application already linked to another job.")
        draft.uncertain_since = None
        draft.save()
        record.store(draft)
        job.stage = "applied"
        job.follow_up = record.cleaned_data["follow_up"] if "follow_up" in request.POST else default_follow_up
        job.save(update_fields=["stage", "follow_up"])
        admin.site.get_model_admin(Opportunity).log_change(request, job, "Applied: recorded manual submission.")
        schedule_capture(draft.pk)
        return redirect("application", pk=pk)
    handoff = None
    portal = prefill_portal(draft.destination)
    checks = packet_checks(draft) if editable and not uncertain else None
    identity = None
    if checks and not job.expired and not changed and not form.errors and draft.destination.startswith("https://"):
        identity = {"company": job.company, "title": job.title, "url": draft.destination,
                    "version": draft.version, "requisition": requisition(draft.snapshot["description"]) or ""}
        if job.himalayas_url and job.himalayas_url.startswith("https://"):
            identity["openUrl"] = job.himalayas_url
    if identity and not checks["blocked"] and not conflict and portal:
        handoff = {**identity, "name": draft.release.full_name, "letter": draft.letter,
                   "document": draft.document, "checksum": draft.checksum(draft.document)}
    return page(request, job, draft=draft, release=draft.release, form=form, record=record, editable=editable, changed=changed,
                checks=checks, handoff=handoff, portal=portal, destination_conflict=conflict, tracking=tracking, dashboard=dashboard,
                observed=observed, detected=detected, portal_changes=portal_changes, open_job=open_job,
                identity=identity, issue_kinds=HandoffIssue.KINDS, destination_host=destination_host(draft.destination),
                archive_form=ArchiveForm(), sent_files=draft.submitted_files.defer("content").order_by("pk"),
                examples=letter_evidence(draft.snapshot, draft.release),
                omit_letter=omit_letter(draft.snapshot), **model_context(request.user),
                pending_variant=draft.variants.filter(approved=None).values_list("sha256", flat=True).first(),
                delivery=delivery, checksum=draft.checksum(draft.document))


@require_GET
def application_file(request, pk, kind):
    job = get_job(request, pk)
    draft = get_object_or_404(Application, job=job, release__owner=request.user)
    if kind == "document":
        data = draft.selected_pdf
        response = HttpResponse(data, content_type="application/pdf")
        name = f"{draft.document}.pdf"
    elif kind == "letter-pdf" and draft.letter.strip():
        from .letter_pdf import letter_pdf
        response = HttpResponse(letter_pdf(draft.letter), content_type="application/pdf")
        name = "cover-letter.pdf"
    elif kind == "letter-docx" and draft.letter.strip():
        response = HttpResponse(letter_docx(draft.letter),
                                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        name = "cover-letter.docx"
    elif kind == "print" and draft.letter:
        return render(request, "tracker/print_letter.html", {"draft": draft})
    elif kind == "letter" and draft.letter:
        response = HttpResponse(draft.letter, content_type="text/plain; charset=utf-8")
        name = "cover-letter.txt"
    else:
        raise Http404
    mode = "inline" if request.GET.get("preview") else "attachment"
    response["Content-Disposition"] = f'{mode}; filename="{name}"'
    return response


@require_POST
@transaction.atomic
def archive_files(request, pk):
    draft = get_object_or_404(Application, job=get_job(request, pk), release__owner=request.user,
                              submitted__isnull=False)
    form = ArchiveForm(request.POST, request.FILES)
    if form.is_valid() and form.cleaned_data["files"]:
        form.store(draft)
        messages.success(request, "Files archived. Identical copies are stored only once.")
    else:
        messages.error(request, " ".join(form.errors.get("files", [])) or "Choose a file to archive.")
    return redirect("application", pk=pk)


@require_GET
def submitted_file(request, pk, file_id):
    item = get_object_or_404(SubmittedFile, pk=file_id, application__job=get_job(request, pk),
                             application__release__owner=request.user, application__submitted__isnull=False)
    if hashlib.sha256(item.content).hexdigest() != item.sha256:
        return HttpResponse("Archived file checksum mismatch.", status=409)
    return FileResponse(BytesIO(item.content), filename=item.filename, as_attachment=True,
                        content_type="application/octet-stream")


@require_GET
def application_extension(request):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for filename in ("manifest.json", "popup.html", "popup.js", "adapter.js", "letter.js",
                         "signals.js", "watch.js", "options.html", "config.js"):
            archive.write(Path(__file__).with_name("apply_extension") / filename, filename)
    stream.seek(0)
    return FileResponse(stream, as_attachment=True, filename="jobsearch-prefill.zip")
