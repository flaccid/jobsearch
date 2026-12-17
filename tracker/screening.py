"""Manual screening questions stored with one private application packet."""
from django import forms

from .contacts import technical_key


def reusable_key(row):
    """Only standalone technical questions, never a conditional or personal decision."""
    if row.get("kind") != "text" or any(row.get(key) for key in ("parent", "units", "choices", "pay_basis")):
        return None
    return technical_key(row["wording"])


class QuestionForm(forms.Form):
    wording = forms.CharField(max_length=1500, label="Employer’s question", widget=forms.Textarea(attrs={"rows": 2}))
    kind = forms.ChoiceField(label="Answer type", initial="text", choices=[
        ("text", "Text"), ("number", "Number"), ("date", "Date (YYYY-MM-DD)"),
        ("single", "Single choice"), ("multi", "Multiple choices"), ("file", "File name"),
    ])
    required = forms.BooleanField(required=False, label="Required by employer")
    answer = forms.CharField(required=False, max_length=10000, widget=forms.Textarea(attrs={"rows": 3}))
    approved = forms.BooleanField(required=False, label="I’ve reviewed this answer")
    reuse = forms.ChoiceField(required=False, label="Reuse", choices=[
        ("", "Use once"), ("remember", "Remember for this exact technical question"),
    ])
    pay_basis = forms.ChoiceField(required=False, label="Pay basis", choices=[
        ("", "Not specified"), ("AUD annual base excluding super", "AUD annual base, excluding super"),
        ("AUD annual package including super", "AUD annual package, including super"), ("AUD day rate", "AUD day rate"),
    ])
    page = forms.IntegerField(required=False, min_value=1, max_value=999)
    units = forms.CharField(required=False, max_length=100, help_text="For example, AUD base per year or weeks.")
    limit = forms.IntegerField(label="Character limit", required=False, min_value=1, max_value=10000)
    choices = forms.CharField(required=False, max_length=4000, label="Choices (one per line)",
                              widget=forms.Textarea(attrs={"rows": 3}))
    parent = forms.IntegerField(required=False, min_value=1, label="Depends on question number")
    when = forms.CharField(required=False, max_length=1000, label="Show when that answer equals")

    def clean(self):
        data = super().clean()
        answer = data.get("answer", "").replace("\r\n", "\n")
        if "answer" not in data:
            return data
        data["answer"] = answer
        kind = data.get("kind")
        options = [line.strip() for line in data.get("choices", "").splitlines() if line.strip()]
        data["choices"] = "\n".join(options)
        if kind in {"single", "multi"} and (not options or len(options) != len(set(options))):
            self.add_error("choices", "List the distinct choices offered by the employer.")
        if bool(data.get("parent")) != bool(data.get("when")):
            self.add_error("when", "Supply both an earlier question number and its triggering answer.")
        if not answer:
            data["approved"] = False
        elif data.get("limit") and len(answer) > data["limit"]:
            self.add_error("answer", f"Shorten the answer to {data['limit']} characters.")
        elif kind in {"single", "multi"}:
            values = answer.splitlines() if kind == "multi" else [answer]
            if len(set(values)) != len(values) or any(value not in options for value in values):
                self.add_error("answer", "Use the exact choices, one selection per line.")
        elif kind in {"number", "date"}:
            field = forms.DecimalField() if kind == "number" else forms.DateField(input_formats=["%Y-%m-%d"])
            try:
                field.clean(answer)
            except forms.ValidationError as error:
                self.add_error("answer", error)
        return data


class QuestionSet(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if self.initial_form_count() != len(self.initial) or self.total_form_count() < len(self.initial):
            raise forms.ValidationError("The question list is incomplete. Reload the saved draft.")
        if any(self.errors):
            return
        self.rows = []
        self.remember = {}
        numbers = {}
        for number, form in enumerate(self.forms, 1):
            data = form.cleaned_data
            if not data or data.pop("DELETE", False):
                continue
            old = form.initial
            remember = data.pop("reuse") == "remember"
            changed = any(data[key] != old.get(key, "") for key in data if key != "approved")
            if data["parent"]:
                parent = numbers.get(data["parent"])
                if not parent:
                    form.add_error("parent", "Choose an earlier question that hasn’t been removed.")
                    return
                data["parent"] = parent
                source = self.rows[parent - 1]
                if source["kind"] in {"single", "multi"} and data["when"] not in source["choices"].splitlines():
                    form.add_error("when", "Use one of the earlier question’s choices.")
                    return
                values = source["answer"].splitlines() if source["kind"] == "multi" else [source["answer"]]
                data["active"] = source["active"] and data["when"] in values
            else:
                data["active"] = True
            if old.get("approved") and changed:
                data["approved"] = False
                data["previous"] = {"answer": old["answer"], "wording": old["wording"]}
            elif old.get("previous") and not data["approved"]:
                data["previous"] = old["previous"]
            if remember:
                key = reusable_key(data)
                if not key:
                    form.add_error("reuse", "Only standalone technical experience questions can be remembered.")
                    return
                if not data["approved"] or not data["active"]:
                    form.add_error("reuse", "Review the saved answer before remembering it.")
                    return
                if key in self.remember:
                    form.add_error("reuse", "Choose only one answer to remember for this question.")
                    return
                self.remember[key] = data["answer"]
            numbers[number] = len(self.rows) + 1
            self.rows.append(data)


Questions = forms.formset_factory(QuestionForm, formset=QuestionSet, extra=0, can_delete=True,
                                  max_num=50, absolute_max=50, validate_max=True)


def needs_review(row):
    return row["active"] and not row["approved"] and (row["required"] or bool(row["answer"]))
