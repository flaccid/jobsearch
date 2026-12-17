import re

from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .drafting import MANUAL
from .models import Application, ContactProfile, Opportunity, SavedAnswer


def technical_key(wording):
    question = " ".join(wording.lower().split())
    if len(question) > 220 or MANUAL.search(question):
        return None
    if not re.fullmatch(r"(?:please )?(?:describe|outline|explain|tell us about) your (?:experience|work) "
                        r"(?:with|using|in|on) [a-z0-9+#., /&()-]+[.?]?", question):
        return None
    if re.search(r"\b(aws|azure|gcp|terraform|kubernetes|docker|gitops|ci/cd|python|go|linux|"
                 r"devops|cloud|platform engineering|infrastructure|helm|jenkins|argocd)\b", question):
        return question


def screening_answers(text):
    answers = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        question, _, answer = line.partition("|")
        question = technical_key(question)
        answer = answer.strip()
        if not answer or len(answer) > 1500 or not question or question in answers:
            raise forms.ValidationError("Use one unique technical question | answer per line, e.g. "
                                        "Describe your experience with Terraform and AWS. | I built … "
                                        "Keep answers under 1,501 characters. Other questions stay manual.")
        answers[question] = answer
    return answers


PREFILL_FIELDS = ("full_name", "first_name", "last_name", "preferred_name", "email", "phone",
                  "linkedin", "portfolio", "interview_format")


class ContactForm(forms.ModelForm):
    confirm = forms.BooleanField(label="I confirm these answers for manual use or prefill when I opt in.")

    class Meta:
        model = ContactProfile
        fields = PREFILL_FIELDS + ("screening", "salary_policy", "availability", "go_level",
                                   "python_level", "javascript_level")
        help_texts = {
            "screening": "Use the exact question, then a vertical bar (|) and your answer. Enter one pair per line.",
        }
        widgets = {"screening": forms.Textarea(attrs={
            "rows": 5, "placeholder": "Describe your experience with Terraform. | I built …",
        })}
        labels = {"linkedin": "LinkedIn URL", "portfolio": "Portfolio URL", "screening": "Reusable screening answers"}

    def clean_screening(self):
        text = self.cleaned_data["screening"]
        screening_answers(text)
        return text


@require_http_methods(["GET"])
def prefill_answers(request, pk):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    get_object_or_404(Application, job_id=pk, release__owner=request.user, submitted__isnull=True,
                      job__in=Opportunity.objects.with_availability().filter(expired=False),
                      uncertain_since__isnull=True, cancelled__isnull=True,
                      job__stage__in=["inbox", "earmarked", "preparing"])
    profile = ContactProfile.objects.filter(owner=request.user).first()
    if not profile:
        return JsonResponse({})
    data = {field: getattr(profile, field) for field in PREFILL_FIELDS}
    data["screening"] = screening_answers(profile.screening)
    return JsonResponse(data)


@require_http_methods(["GET", "POST"])
def contacts(request):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    profile = ContactProfile.objects.filter(owner=request.user).first()
    saved = SavedAnswer.objects.filter(owner=request.user)
    if request.method == "POST" and request.POST.get("action") == "forget":
        answer_id = request.POST.get("answer_id", "")
        if re.fullmatch(r"[0-9]{1,18}", answer_id):
            saved.filter(pk=answer_id).delete()
        return redirect("contacts")
    if request.method == "POST" and request.POST.get("action") == "delete":
        saved.delete()
        if profile:
            profile.delete()
        return redirect("contacts")
    form = ContactForm(request.POST if request.method == "POST" else None, instance=profile, label_suffix="")
    form.fields["interview_format"].choices = [("", "Choose per application"), *ContactProfile.interview_format.field.choices]
    if form.is_valid():
        form.instance.owner = request.user
        form.save()
        return redirect("contacts")
    return render(request, "tracker/contacts.html", {
        **admin.site.each_context(request), "title": "Private answer bank", "form": form,
        "confirmed": profile and profile.confirmed, "saved_answers": saved.select_related("source").order_by("question"),
    })
