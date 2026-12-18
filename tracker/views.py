import json
import re
from calendar import monthrange
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.http import Http404
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Max
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .alerts import import_alert
from .job_search import DEFAULT_LIMIT, LOOKBACK_DAYS, PROVIDERS, QUERIES, SEARCH_DAYS, title_matches
from .matching import ranked_matches
from .models import ImportRun, Listing, Opportunity, SearchReview
from .pilot import listing_id
from .pilot_review import review_window


def due_search_review(user):
    first = Opportunity.objects.order_by("created").values_list("created", flat=True).first()
    if not first:
        return None
    started = timezone.localdate(first)
    years, month = divmod(started.month + 1, 12)
    year, month = started.year + years, month + 1
    due = started.replace(year=year, month=month, day=min(started.day, monthrange(year, month)[1]))
    if due <= timezone.localdate() and not SearchReview.objects.filter(owner=user, started=started).exists():
        return started


@require_POST
def dismiss_search_review(request):
    if not request.user.has_perm("tracker.view_opportunity"):
        raise PermissionDenied
    started = due_search_review(request.user)
    if started and request.POST.get("started") == started.isoformat():
        SearchReview.objects.update_or_create(owner=request.user, defaults={"started": started})
    return redirect("admin:index")


def ranked_jobs(request):
    if not request.user.has_perm("tracker.view_opportunity"):
        raise PermissionDenied
    jobs = Opportunity.objects.with_source_link().filter(expired=False, stage__in=["inbox", "earmarked"]).exclude(
        application__isnull=False, application__cancelled__isnull=True
    ).exclude(
        eligibility="ineligible"
    ).annotate(latest_seen=Max("listings__last_seen"))
    matches = ranked_matches(jobs.iterator(), request.user)
    return render(request, "tracker/ranked_jobs.html", {
        **admin.site.each_context(request), "title": "Ranked matches",
        "page": Paginator(matches, 25).get_page(request.GET.get("page")),
    })


def source_pilot(request):
    if not request.user.has_perms(("tracker.view_opportunity", "tracker.view_employerboard")):
        raise PermissionDenied
    directory = settings.DATA / ("source-refresh" if settings.LIVE_FEEDS else "source-pilot")
    days = {p.stem: p for p in sorted(directory.glob("????-??-??.json"), reverse=True)}
    selected = request.GET.get("date", next(iter(days), ""))
    if selected and selected not in days:
        raise Http404
    day = json.loads(days[selected].read_text()) if selected else {}
    if "baseline_keys" in day:
        day["baseline"] = day.pop("baseline_keys")
    now = timezone.now()
    expired = set(Listing.objects.filter(expires_at__lte=now, board__startswith="feed:").values_list(
        "board", "external_id")) if settings.LIVE_FEEDS else set()
    for name, source in day.get("sources", {}).items():
        if name == "himalayas":
            # Reports are observations, not another copy of the vacancy feed.
            # Also suppress legacy ads for which we lack a reliable deadline.
            source.pop("candidates", None)
            source.pop("observations", None)
            continue
        visible = []
        for candidate in source.get("candidates", []):
            if ((candidate.get("expires") and candidate["expires"] <= now.timestamp())
                    or (f"feed:{name}", listing_id(candidate["id"])) in expired):
                continue
            visible.append(candidate)
        source["candidates"] = visible
    state_path = directory / "state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    boards = [b for b in state.get("boards", {}).values() if b.get("australian")]
    return render(request, "tracker/source_pilot.html", {
        **admin.site.each_context(request), "title": "Source refresh" if settings.LIVE_FEEDS else "Source pilot",
        "live": settings.LIVE_FEEDS, "days": days, "day": day,
        "comparison": review_window(days, selected, request.user, settings.LIVE_FEEDS) if selected else None,
        "boards": boards, "screened": len(state.get("boards", {})), "start": state.get("start"),
    })


def search_settings(request):
    titles = ["Senior Platform Engineer", "DevOps Engineer", "Site Reliability Engineer",
              "Cloud Architect", "Forward Deployed Software Engineer", "Product Engineer",
              "AI Infrastructure Engineer", "Integration Engineer", "Cloud Support Engineer"]
    title_filter = re.compile(settings.JOB_TITLE_PATTERN)
    checks = ImportRun.source_checks() if request.user.has_perm("tracker.view_importrun") else {}
    links = []
    for term in QUERIES:
        seek = "https://www.seek.com.au/remote-" + term.lower().replace(" ", "-") + "-jobs"
        linkedin = "https://www.linkedin.com/jobs/search/?" + urlencode(
            {"keywords": term, "location": "Australia", "f_WT": "2", "sortBy": "DD"})
        links.append((term, seek, linkedin))
    return render(request, "tracker/search_settings.html", {
        **admin.site.each_context(request),
        "title": "Search settings",
        "searches": links,
        "scheduled": [PROVIDERS[site] for site in settings.JOBSPY_SITES],
        "coverage": [(Listing.label_for_board(source), run) for source, run in checks.items()],
        "ashby": list(settings.ASHBY_BOARDS.values()),
        "days": SEARCH_DAYS,
        "limit": DEFAULT_LIMIT,
        "lookback": LOOKBACK_DAYS,
        "pattern": title_filter.pattern,
        "live": settings.LIVE_FEEDS,
        "examples": [(title, title_matches(title, title_filter)) for title in titles],
    })


class AlertForm(forms.Form):
    message = forms.FileField(label="Saved alert email (.eml)")


def upload_alert(request):
    if not settings.EMAIL_IMPORT_ENABLED:
        raise Http404
    if not request.user.has_perms(("tracker.add_opportunity", "tracker.change_opportunity")):
        raise PermissionDenied
    form = AlertForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            counts = import_alert(form.cleaned_data["message"])
        except ValueError as exc:
            form.add_error("message", str(exc))
        else:
            messages.success(request, "Alert imported: " + ", ".join(f"{n} {key}" for key, n in counts.items()))
            return redirect("admin:tracker_opportunity_changelist")
    return render(request, "tracker/import_alert.html", {
        **admin.site.each_context(request), "title": "Import saved job alert", "form": form,
    })
