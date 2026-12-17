from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .drafting import BRIDGE_MODELS, model_enabled
from .models import WritingPreferences


class WritingForm(forms.ModelForm):
    preferred_model = forms.ChoiceField(
        label="Preferred drafting model", required=False,
        choices=[("", "Use deployment default"), *BRIDGE_MODELS.items()],
        help_text="Preselects a model when connected. You still choose whether to send each request.",
    )

    class Meta:
        model = WritingPreferences
        fields = ("identity", "style", "preferred_model")
        labels = {"identity": "Professional identity and career goals", "style": "Writing instructions"}
        widgets = {key: forms.Textarea(attrs={"rows": 5, "cols": 75}) for key in ("identity", "style")}
        help_texts = {
            "identity": "Guides the focus of letters. Approved career examples remain the source for factual claims.",
            "style": "Applies to letters and technical answers. Leave blank for the standard Australian English style.",
        }


@require_http_methods(["GET", "POST"])
def writing_preferences(request):
    if not request.user.has_perm("tracker.change_opportunity"):
        raise PermissionDenied
    saved = WritingPreferences.objects.filter(owner=request.user).first()
    initial = {} if saved else {
        "identity": "I’m looking for an engineering role where I can build reliable tools for other developers.",
        "style": ("Write in direct, professional Australian English. Use plain language and concrete examples. "
                  "Explain why the work matters to developers. Avoid corporate jargon, canned enthusiasm "
                  "and long lists of tools."),
    }
    form = WritingForm(request.POST if request.method == "POST" else None, instance=saved, initial=initial)
    if not (settings.DRAFT_BRIDGE_KEY and model_enabled(request.user)):
        del form.fields["preferred_model"]
    if form.is_valid():
        form.instance.owner = request.user
        form.save()
        messages.success(request, "Writing preferences saved. Existing drafts are unchanged.")
        return redirect("writing_preferences")
    return render(request, "tracker/writing.html", {
        **admin.site.each_context(request), "title": "Professional identity and writing preferences",
        "form": form, "saved": saved,
    })
