from hashlib import sha256

from django import forms
from datetime import timedelta
from django.utils import timezone
from django.db.models import Case, Count, Max, Q, Value, When
from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.cache import cache
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils.html import format_html, format_html_join

from .matching import destination_outcomes, match_summary, related_jobs
from .models import APPLICATION_STAGES, CLOSE_REASONS, EmployerBoard, ImportRun, Listing, Opportunity, Revision
from .remuneration import remuneration

admin.site.index_title = "Home"
admin.site.index_template = "tracker/index.html"


class PasswordLoginForm(AdminAuthenticationForm):
    def clean(self):
        # One web process. Limit repeated attempts without blocking Google sign-in.
        username = self.cleaned_data.get("username", "").casefold()
        key = "password-attempts:" + sha256(username.encode()).hexdigest()
        for bucket, limit in (("password-attempts:total", 40), (key, 6)):
            cache.add(bucket, 0, timeout=300)
            try:
                attempts = cache.incr(bucket)
            except ValueError:  # Window expired between the two cache calls.
                cache.add(bucket, 1, timeout=300)
                attempts = 1
            if attempts > limit:
                raise forms.ValidationError("Too many password attempts. Try again in five minutes.")
        data = super().clean()
        if self.get_user():
            cache.delete(key)
        return data


admin.site.login_form = PasswordLoginForm


class BrandingForm(forms.Form):
    name = forms.CharField(label="Site name", max_length=100, required=False,
                           help_text="Shown in the header and browser tab for everyone. Leave blank for JobSearch.")


@admin.register(EmployerBoard)
class Watchlist(admin.ModelAdmin):
    list_display = ("company", "slug", "status", "location", "reason")
    list_filter = ("status",)
    search_fields = ("company", "slug", "reason")
    autocomplete_fields = ("evidence",)
    readonly_fields = ("board_link",)
    fieldsets = ((None, {
        "description": "Monitoring includes this board in the production refresh. Suggested and paused "
                       "boards are not polled for vacancies.",
        "fields": ("company", "slug", "board_link", "status", "reason", "evidence", "location"),
    }),)

    @admin.display(description="Verify board")
    def board_link(self, board):
        if board and board.slug:
            return format_html('<a href="https://job-boards.greenhouse.io/{}">View employer board</a>', board.slug)
        return "Save the board ID to view its postings."


class ReadOnly:
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class OpportunityForm(forms.ModelForm):
    class Meta:
        model = Opportunity
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and "company" in self.fields and self.instance.listings.filter(board__startswith="alert:").exists():
            self.fields["company"].required = False

    def clean(self):
        data = super().clean()
        stage = data.get("stage")
        if stage == "closed" and self.instance.stage in dict(APPLICATION_STAGES):
            self.add_error("stage", "Use Closed Won or Closed Lost to record the application outcome.")
        if stage in CLOSE_REASONS:
            reasons = CLOSE_REASONS[stage]
            if stage == "closed_won" and not data.get("close_reason"):
                data["close_reason"] = "job_offer"
            elif data.get("close_reason") not in reasons:
                self.add_error("close_reason", f"Choose a reason for this stage: {', '.join(reasons.values())}.")
        elif self.instance.stage in CLOSE_REASONS:
            # Reopening starts a fresh decision; the closure remains in History.
            data.update(close_reason="", close_note="")
        elif data.get("close_reason") or data.get("close_note"):
            self.add_error("stage", "Choose Closed to record a close reason or note.")
        return data


TRIAGE = ("inbox", "tenure_check", "remote_check")
READY = ("earmarked", "preparing")
IN_PROGRESS = ("applied", "screening", "interviewing")
QUEUES = {
    "triage": ("Needs triage", TRIAGE),
    "ready": ("Ready to apply", READY),
    "progress": ("In progress", IN_PROGRESS),
    "open": ("Open", TRIAGE + READY + IN_PROGRESS),
    "expired": ("Expired", ("expired",)),
    "all_closed": ("Closed", tuple(CLOSE_REASONS)),
    "all": ("All", None),
}


def queue_stage():
    return Case(When(expired=True, stage__in=TRIAGE + READY, then=Value("expired")), default="stage")


def queue_counts(jobs):
    return dict(jobs.with_availability().order_by().values_list(queue_stage()).annotate(total=Count("pk")))


def dashboard(user):
    counts = queue_counts(Opportunity.objects.all())
    total = sum(counts.values())
    statuses = []
    end = 0
    for key in ("triage", "ready", "progress", "expired", "all_closed"):
        if key == "expired" and not counts.get("expired"):
            continue
        label, stages = QUEUES[key]
        count = sum(counts.get(stage, 0) for stage in stages)
        end += count
        statuses.append({"key": key, "label": label, "count": count, "end": end})

    interviewed = LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(Opportunity), action_flag=CHANGE,
        change_message="Stage changed to Interviewing.",
    ).values("object_id")
    sources = []
    rows = Opportunity.objects.values("listings__board").annotate(
        count=Count("pk", distinct=True),
        qualified=Count("pk", distinct=True, filter=Q(eligibility="remote_au")),
        submitted=Count("pk", distinct=True, filter=Q(application__submitted__isnull=False,
                                                      application__release__owner=user)),
        interviews=Count("pk", distinct=True, filter=Q(stage="interviewing") | Q(pk__in=interviewed)),
    ).order_by("-count", "listings__board")
    reasons = {}
    for board, stage, reason, count in Opportunity.objects.filter(stage__in=["closed", "closed_lost"]).values_list(
        "listings__board", "stage", "close_reason"
    ).annotate(total=Count("pk", distinct=True)):
        reasons.setdefault(board, []).append(f"{CLOSE_REASONS[stage][reason]}: {count}")
    for row in rows:
        board = row.pop("listings__board")
        sources.append({**row, "key": board or ":manual", "reasons": reasons.get(board, []),
                        "label": Listing.label_for_board(board) if board else "Manual entry"})
    incomplete = []
    if user.has_perm("tracker.view_importrun"):
        latest = ImportRun.objects.filter(board__startswith="jobspy:", finished__isnull=False).order_by().values(
            "board").annotate(last=Max("pk")).values("last")
        for run in ImportRun.objects.filter(pk__in=latest).exclude(error="").only("board", "finished", "error"):
            status = next((code for code in ("HTTP 403", "HTTP 429") if code in run.error), "")
            incomplete.append({"source": Listing.label_for_board(run.board), "status": status,
                               "finished": run.finished, "retry": run.finished + timedelta(hours=24) if status else None})
    return {"incomplete_searches": incomplete,
            "destinations": destination_outcomes(user) if user.has_perm("tracker.change_opportunity") else [],
            "statuses": statuses, "total": total, "open_count": total - statuses[-1]["count"] - counts.get("expired", 0),
            "sources": sources, "overlap": sum(s["count"] for s in sources) > total}


class StageFilter(admin.SimpleListFilter):
    title = "stage"
    parameter_name = "stage__exact"

    def lookups(self, request, model_admin):
        return Opportunity._meta.get_field("stage").choices

    def selected(self, params):
        if self.value():
            return self.value()
        if params.get("close_reason__exact"):
            return "all_closed"
        return "progress" if params.get("reminder") else "triage"

    def choices(self, changelist):
        for value, label in self.lookup_choices:
            remove = ["close_reason__exact"] if value not in CLOSE_REASONS else []
            yield {"selected": value == self.selected(changelist.params), "display": label,
                   "query_string": changelist.get_query_string({self.parameter_name: value}, remove)}

    def queryset(self, request, queryset):
        stage = self.selected(request.GET)
        stages = QUEUES[stage][1] if stage in QUEUES else (stage,)
        return queryset if stages is None else queryset.alias(queue_stage=queue_stage()).filter(queue_stage__in=stages)

    def queues(self, request, changelist):
        # Keep search and non-stage filters, including joins and freshness annotations.
        matches = changelist.get_queryset(request, exclude_parameters=self.expected_parameters())
        counts = queue_counts(Opportunity.objects.filter(pk__in=matches.values("pk")))
        for key, (label, stages) in QUEUES.items():
            if key == "expired" and not counts.get("expired") and self.value() != "expired":
                continue
            yield {
                "label": label, "selected": key == self.selected(request.GET),
                "count": sum(counts.get(stage, 0) for stage in stages) if stages else sum(counts.values()),
                "url": changelist.get_query_string({
                    self.parameter_name: None if key == "triage" and not (
                        request.GET.get("reminder") or request.GET.get("close_reason__exact")
                    ) else key
                }),
            }


class ReminderFilter(admin.SimpleListFilter):
    title = "application reminders"
    parameter_name = "reminder"

    def lookups(self, request, model_admin):
        return [("due", "Due or overdue"), ("week", "Next 7 days")]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        today = timezone.localdate()
        active = queryset.filter(stage__in=IN_PROGRESS)
        if self.value() == "due":
            return active.filter(follow_up__lte=today)
        return active.filter(follow_up__gt=today, follow_up__lte=today + timedelta(days=7))


class FreshnessFilter(admin.SimpleListFilter):
    title = "source freshness"
    parameter_name = "freshness"

    def lookups(self, request, model_admin):
        return [("recent", "Seen within 7 days"), ("older", "Last seen over 7 days ago")]

    def queryset(self, request, queryset):
        cutoff = timezone.now() - timedelta(days=7)
        if self.value() == "recent":
            return queryset.filter(latest_seen__gte=cutoff)
        if self.value() == "older":
            return queryset.filter(latest_seen__lt=cutoff)
        return queryset


class SourceFilter(admin.SimpleListFilter):
    title = "source"
    parameter_name = "source"

    def lookups(self, request, model_admin):
        boards = Listing.objects.order_by("board").values_list("board", flat=True).distinct()
        return [(":manual", "Manual entry")] + [(board, Listing.label_for_board(board)) for board in boards]

    def queryset(self, request, queryset):
        if self.value() == ":manual":
            return queryset.filter(listings__isnull=True)
        if self.value():
            return queryset.filter(listings__board=self.value()).distinct()
        return queryset


@admin.register(Opportunity)
class Inbox(admin.ModelAdmin):
    form = OpportunityForm
    list_display = ("title", "company", "rem", "upstream_ad", "sources", "location", "eligibility", "stage", "priority", "follow_up", "created")
    list_filter = (StageFilter, ReminderFilter, "close_reason", "eligibility", SourceFilter, FreshnessFilter, "created", "follow_up")
    search_fields = ("company", "title", "description", "notes")
    ordering = ("priority", "-created")
    actions = ("earmark",)
    change_form_template = "tracker/opportunity_detail.html"
    change_list_template = "tracker/source_change_list.html"

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {"title": "Opportunities", **(extra_context or {})})

    def get_list_display(self, request):
        columns = super().get_list_display(request)
        stage = request.GET.get(StageFilter.parameter_name)
        if stage == "all_closed" or stage in CLOSE_REASONS or request.GET.get("close_reason__exact"):
            index = columns.index("company") + 1
            return (*columns[:index], "close_reason", *columns[index:])
        return columns

    def get_changelist_instance(self, request):
        cl = super().get_changelist_instance(request)
        stage = next(spec for spec in cl.filter_specs if isinstance(spec, StageFilter))
        cl.queues = list(stage.queues(request, cl))
        return cl

    def get_queryset(self, request):
        return super().get_queryset(request).with_source_link().prefetch_related("listings").annotate(
            latest_seen=Max("listings__last_seen"))

    @admin.display(description="Rem", empty_value="—")
    def rem(self, job):
        return remuneration(job.title, job.description)

    @admin.display(description="Source")
    def sources(self, job):
        return ", ".join(dict.fromkeys(item.source_label for item in job.listings.all())) or "Manual entry"

    @admin.display(description="Original ad")
    def upstream_ad(self, job):
        if getattr(job, "expired", False):
            return "Posting expired"
        if getattr(job, "himalayas_url", "") and job.himalayas_url.startswith("https://"):
            return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Himalayas ↗</a>', job.himalayas_url)
        if job.url.startswith(("https://", "http://")):
            return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Open job ad ↗</a>', job.url)
        return "No link supplied"

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        if obj:
            context["upstream_ad"] = self.upstream_ad(obj)
            context["related_jobs"] = related_jobs(obj, request.user)
            if not obj.expired:
                context["match_summary"] = match_summary(obj)
            if self.has_change_permission(request, obj):
                if hasattr(obj, "application"):
                    if obj.application.release.owner_id == request.user.pk:
                        if obj.application.cancelled:
                            context["application_label"] = "View cancelled draft"
                        else:
                            context["application_label"] = "View application" if obj.application.submitted else "Resume application"
                elif not obj.expired and obj.stage in {"inbox", "earmarked", "preparing"}:
                    context["application_label"] = "Apply"
            context["captures"] = Revision.objects.filter(listing__job=obj).exclude(
                listing__expires_at__lte=timezone.now()).select_related("listing").order_by("-pk")
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_exclude(self, request, obj=None):
        if getattr(obj, "expired", False):
            return ("description", "url")
        if obj and obj.listings.exclude(board__startswith="alert:").exists():
            return ("description",)
        return super().get_exclude(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    def construct_change_message(self, request, form, formsets, add=False):
        obj = form.instance
        if obj.stage in CLOSE_REASONS and (add or {"stage", "close_reason", "close_note"}.intersection(form.changed_data)):
            return f"{obj.get_stage_display()}: {obj.get_close_reason_display()}" + (f" — {obj.close_note}" if obj.close_note else "")
        if not add and "stage" in form.changed_data:
            return f"Stage changed to {obj.get_stage_display()}."
        return super().construct_change_message(request, form, formsets, add)

    def save_model(self, request, obj, form, change):
        if change and obj.listings.exists():
            fields = set(form.changed_data) & {"stage", "priority", "notes", "eligibility", "follow_up",
                                               "close_reason", "close_note"}
            if "stage" in fields:
                fields.update(("close_reason", "close_note"))
            fields.update(set(form.changed_data) & {"company", "description", "location"} -
                          set(self.get_readonly_fields(request, obj)))
            obj.save(update_fields=fields)
        else:
            super().save_model(request, obj, form, change)

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.listings.exists():
            if getattr(obj, "expired", False):
                return ("company", "title", "location")
            if not obj.listings.exclude(board__startswith="alert:").exists():
                return ("title", "url")
            return ("company", "title", "url", "location")
        return ()

    @admin.action(description="Earmark selected opportunities", permissions=["change"])
    @transaction.atomic
    def earmark(self, request, queryset):
        jobs = list(queryset.with_availability().filter(stage="inbox", expired=False))
        for job in jobs:
            LogEntry.objects.create(user=request.user, content_type=ContentType.objects.get_for_model(job),
                                    object_id=str(job.pk), object_repr=str(job)[:200], action_flag=CHANGE,
                                    change_message=f"{job.stage} → earmarked")
        Opportunity.objects.filter(pk__in=[job.pk for job in jobs]).update(stage="earmarked")
        self.message_user(request, f"Earmarked {len(jobs)} opportunities.")


@admin.register(ImportRun)
class Health(ReadOnly, admin.ModelAdmin):
    search_fields = ("outcomes", "board")
    search_help_text = "Search for a LinkedIn posting ID or a source."
    change_list_template = "tracker/source_change_list.html"
    list_display = ("board", "started", "finished", "results", "error")
    ordering = ("-started",)

    @admin.display(description="Results")
    def results(self, run):
        return format_html_join(" ", "<span>{} <strong>{}</strong></span>", (
            (key.replace("_", " "), value) for key, value in run.counts.items()
        )) or "—"
