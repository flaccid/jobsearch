from django.contrib import messages
from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path


class WorkbenchAdminConfig(AdminConfig):
    default_site = "tracker.admin_site.WorkbenchAdminSite"


class WorkbenchAdminSite(AdminSite):
    enable_nav_sidebar = False
    site_header = site_title = "JobSearch"
    login_template = "tracker/login.html"
    logout_template = "tracker/logged_out.html"

    def login(self, request, extra_context=None):
        from django.conf import settings
        from django.http import HttpResponseNotAllowed
        if settings.GOOGLE_ONLY and request.method == "POST":
            return HttpResponseNotAllowed(["GET", "HEAD"])
        return super().login(request, extra_context)

    def each_context(self, request):
        from django.conf import settings
        from .models import SiteBranding
        context = super().each_context(request)
        context["google_enabled"] = bool(settings.GOOGLE_CLIENT)
        context["google_only"] = settings.GOOGLE_ONLY
        name = SiteBranding.objects.filter(pk=1).values_list("name", flat=True).first()
        if name:
            context.update(site_header=name, site_title=name)
        context["can_brand"] = request.user.has_perm("tracker.change_sitebranding")
        context["show_management"] = context["can_brand"] or bool(self.get_app_list(request, "auth")) or any(
            request.user.has_perm(f"tracker.view_{model}")
            for model in ("employerboard", "importrun", "opportunity")
        )
        match = request.resolver_match
        if match:
            context["management_page"] = match.view_name in {"admin:management", "search_settings", "source_pilot"} or (
                match.view_name.startswith(("admin:auth_", "admin:tracker_employerboard_", "admin:tracker_importrun_"))
            )
            if context["management_page"]:
                context["active_section"] = "admin"
            elif match.view_name.startswith("admin:tracker_opportunity_") or match.view_name in {
                "qualify", "application", "career_release", "import_alert", "ranked_jobs", "discovery",
            }:
                context["active_section"] = "opportunities"
            elif match.view_name in {"materials", "review_release"}:
                context["active_section"] = "materials"
            elif match.view_name == "rehearsal":
                context["active_section"] = "rehearsal"
            if match.view_name in {"admin:index", "admin:tracker_opportunity_changelist"} and request.user.has_perm("tracker.view_opportunity"):
                from django.utils import timezone
                from .models import Opportunity
                from .views import due_search_review
                context["search_review"] = due_search_review(request.user)
                context["due_count"] = Opportunity.objects.filter(
                    stage__in=["applied", "screening", "interviewing"], follow_up__lte=timezone.localdate()
                ).count()
        return context

    def index(self, request, extra_context=None):
        from .admin import dashboard
        context = dashboard(request.user) if request.user.has_perm("tracker.view_opportunity") else {}
        return super().index(request, {**context, **(extra_context or {})})

    def get_urls(self):
        return [
            path("admin/", self.admin_view(self.management), name="management"),
            *super().get_urls(),
        ]

    def management(self, request):
        from django.conf import settings
        from django.db.models import Count
        from .admin import BrandingForm
        from .models import EmployerBoard, ImportRun, SiteBranding
        context = self.each_context(request)
        if not context["show_management"]:
            raise Http404
        form = BrandingForm(request.POST if request.method == "POST" else None,
                            initial={"name": context["site_header"]})
        if request.method == "POST":
            if not context["can_brand"]:
                raise PermissionDenied
            if form.is_valid():
                name = form.cleaned_data["name"]
                if name:
                    SiteBranding.objects.update_or_create(pk=1, defaults={"name": name})
                else:
                    SiteBranding.objects.filter(pk=1).delete()
                messages.success(request, "Site name saved.")
                return redirect("admin:management")
        if request.user.has_perm("tracker.view_employerboard"):
            context["board_counts"] = dict(EmployerBoard.objects.values_list("status").annotate(total=Count("pk")))
        if request.user.has_perm("tracker.view_importrun"):
            context["latest_run"] = ImportRun.objects.only("board", "started", "finished", "error").order_by("-started").first()
        return TemplateResponse(request, "tracker/management.html", {
            **context, "title": "Admin", "accounts": self.get_app_list(request, "auth"),
            "live": settings.LIVE_FEEDS, "branding": form,
        })
