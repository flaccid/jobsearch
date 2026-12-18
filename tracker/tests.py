from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from unittest.mock import patch

from .management.commands.import_greenhouse import ingest
from .models import EmployerBoard, Opportunity, Revision


class NavigationTests(TestCase):
    def test_search_review_calendar_boundary_and_personal_dismissal(self):
        from datetime import date, datetime, timezone
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        job = Opportunity.objects.create(title="Test")
        Opportunity.objects.filter(pk=job.pk).update(created=datetime(2026, 12, 31, tzinfo=timezone.utc))
        home = reverse("admin:index")
        listing = reverse("admin:tracker_opportunity_changelist")
        dismiss = reverse("dismiss_search_review")
        with patch("django.utils.timezone.localdate", side_effect=lambda value=None: value.date() if value else date(2027, 2, 27)):
            self.assertNotContains(self.client.get(home), "Two-month search review")
        with patch("django.utils.timezone.localdate", side_effect=lambda value=None: value.date() if value else date(2027, 2, 28)):
            self.assertContains(self.client.get(home), "Two-month search review")
            self.assertContains(self.client.get(listing), "Two-month search review")
            self.assertEqual(self.client.get(dismiss).status_code, 405)
            self.assertRedirects(self.client.post(dismiss, {"started": "2026-12-31"}), home)
            self.assertNotContains(self.client.get(listing), "Two-month search review")
            self.client.force_login(get_user_model().objects.create_superuser("other"))
            self.assertContains(self.client.get(home), "Two-month search review")

    def test_site_branding_permissions_escaping_and_reset(self):
        from django.contrib.auth.models import Permission
        url = reverse("admin:management")
        owner = get_user_model().objects.create_superuser("owner")
        self.client.force_login(owner)
        self.assertContains(self.client.get(url), ">JobSearch</a>")
        self.assertRedirects(self.client.post(url, {"name": "A & B <jobs>"}), url)
        staff = get_user_model().objects.create_user("reader", is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename="view_opportunity"))
        self.client.force_login(staff)
        self.assertNotContains(self.client.get(url), "Save site name")
        self.assertEqual(self.client.post(url, {"name": "Other"}).status_code, 403)
        page = self.client.get(reverse("admin:password_change"))
        self.assertContains(page, "A &amp; B &lt;jobs&gt;</a>")
        self.assertContains(page, "A &amp; B &lt;jobs&gt;</title>")
        self.client.force_login(owner)
        self.assertRedirects(self.client.post(url, {"name": "  "}), url)
        self.assertContains(self.client.get(reverse("admin:index")), ">JobSearch</a>")

    def test_account_management_has_its_own_section(self):
        self.client.force_login(get_user_model().objects.create_superuser("admin-test"))
        inbox = self.client.get(reverse("admin:tracker_opportunity_changelist"))
        self.assertContains(inbox, reverse("admin:management"))
        self.assertNotContains(inbox, "Authentication and Authorization")
        self.assertNotContains(inbox, "Welcome,")
        self.assertNotContains(inbox, "View site")
        self.assertNotContains(inbox, 'id="nav-sidebar"')
        self.assertNotContains(inbox, 'class="breadcrumbs"')
        self.assertNotContains(inbox, reverse("search_settings"))
        page = self.client.get(reverse("admin:management"))
        self.assertContains(page, reverse("admin:auth_user_changelist"))
        self.assertContains(page, reverse("admin:auth_group_changelist"))
        for name in ("search_settings", "source_pilot", "admin:tracker_employerboard_changelist",
                     "admin:tracker_importrun_changelist"):
            self.assertContains(page, reverse(name))
        self.assertRedirects(self.client.get("/pilot/?date=2026-01-01"),
                             reverse("source_pilot") + "?date=2026-01-01", fetch_redirect_response=False)
        self.client.force_login(get_user_model().objects.create_user("staff-test", is_staff=True))
        self.assertNotContains(self.client.get(reverse("admin:index")), 'href="/admin/"')
        self.assertEqual(self.client.get(reverse("admin:management")).status_code, 404)

    def test_dashboard_counts_jobs_once_per_source_and_links_all_stages(self):
        from django.utils import timezone
        self.client.force_login(get_user_model().objects.create_superuser("dashboard-test"))
        job = Opportunity.objects.create(title="Engineer", company="Example", stage="applied")
        for i, board in enumerate(["feed:lever", "feed:lever", "jobspy:seek"]):
            job.listings.create(board=board, external_id=str(i), last_seen=timezone.now())
        Opportunity.objects.create(title="Manual", company="Example", stage="closed", close_reason="role_filled")
        page = self.client.get(reverse("admin:index"))
        self.assertContains(page, "Recent actions")
        self.assertContains(page, "stage__exact=all&amp;source=feed%3Alever")
        self.assertEqual(page.context["total"], 2)
        self.assertEqual(page.context["open_count"], 1)
        self.assertTrue(page.context["overlap"])
        for source in page.context["sources"]:
            self.assertEqual(source["count"], 1)
            results = self.client.get(reverse("admin:tracker_opportunity_changelist"),
                                      {"source": source["key"], "stage__exact": "all"})
            self.assertEqual(results.context["cl"].result_count, 1)


class ProductionSourceTests(TestCase):
    @override_settings(JOBSPY_SITES=("seek",))
    def test_blocked_seek_pauses_only_that_source_and_shows_partial_coverage(self):
        from datetime import timedelta
        from django.utils import timezone
        import pandas as pd
        from .models import ImportRun

        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        blocked = pd.DataFrame([dict(title="DevOps Engineer", job_url="https://www.seek.com.au/job/80")])
        blocked.attrs["errors"] = {"seek": "response status code 403 (blocked: private diagnostic)"}
        with patch("tracker.management.commands.import_jobspy.scrape_jobs",
                   side_effect=[blocked, pd.DataFrame()]) as scrape, \
             patch("tracker.management.commands.import_jobspy.SeekDetails._fetch_details") as details:
            call_command("import_jobspy", query="DevOps")
            call_command("import_jobspy", site=["seek"])
        self.assertEqual(scrape.call_count, 2)
        details.assert_not_called()
        self.assertEqual(ImportRun.objects.get(board="jobspy:linkedin").error, "")
        run = ImportRun.objects.get(board="jobspy:seek")
        self.assertEqual(run.error, "HTTP 403")
        self.assertEqual(run.outcomes, {"80": "details deferred"})
        page = self.client.get(reverse("admin:index"))
        self.assertContains(page, "HTTP 403")
        self.assertNotContains(page, "private diagnostic")
        run.finished = timezone.now() - timedelta(hours=25)
        run.save()
        with patch("tracker.management.commands.import_jobspy.scrape_jobs", return_value=pd.DataFrame()) as scrape:
            call_command("import_jobspy", site=["seek"], query="DevOps")
        scrape.assert_called_once()
        self.assertNotContains(self.client.get(reverse("admin:index")), "Incomplete searches")

    def test_seek_details_block_stops_lookups_and_unexpected_errors_still_fail(self):
        import pandas as pd
        from django.core.management.base import CommandError
        from .models import ImportRun
        from .management.commands.import_jobspy import SeekDetails

        rows = pd.DataFrame([dict(title="DevOps Engineer", job_url=f"https://www.seek.com.au/job/{n}")
                             for n in (80, 81)])
        def denied(details, ids):
            details.warnings.append("job details: response status code 403")
            return {}

        with patch("tracker.management.commands.import_jobspy.scrape_jobs", return_value=rows), \
             patch.object(SeekDetails, "_fetch_details", autospec=True, side_effect=denied) as lookup:
            call_command("import_jobspy", site=["seek"])
        lookup.assert_called_once()
        self.assertIn("HTTP 403", ImportRun.objects.get().error)
        failed = pd.DataFrame()
        failed.attrs["errors"] = {"linkedin": "response status code 503"}
        with patch("tracker.management.commands.import_jobspy.scrape_jobs", return_value=failed), \
             self.assertRaisesMessage(CommandError, "HTTP 503"):
            call_command("import_jobspy", site=["linkedin"])

    def test_seek_fetches_single_ads_before_qualification_and_skips_missing_details(self):
        import pandas as pd
        from .models import ImportRun

        rows = pd.DataFrame([dict(title="Leader, Integration & DevOps", is_remote=True,
                                  job_type="fulltime", job_url=f"https://www.seek.com.au/job/{n}")
                             for n in (80, 81, 82, 80)])
        with patch("tracker.management.commands.import_jobspy.scrape_jobs", return_value=rows) as scrape, \
             patch("tracker.management.commands.import_jobspy.SeekDetails._fetch_details", side_effect=[
                 {"seek-80": {"description": "<p>Permanent role.</p>"}},
                 {"seek-81": {"description": "Lead consulting engagements."}},
                 {},
             ]) as details:
            call_command("import_jobspy", site=["seek"], query="DevOps")
        self.assertFalse(scrape.call_args.kwargs["fetch_description"])
        self.assertEqual([call.args[0] for call in details.call_args_list], [["seek-80"], ["seek-81"], ["seek-82"]])
        job = Opportunity.objects.get()
        self.assertEqual((job.description, job.stage), ("Permanent role.", "remote_check"))
        self.assertEqual(ImportRun.objects.get().outcomes, {"82": "missing description"})

    def test_scheduled_searches_and_rate_limit(self):
        import pandas as pd
        import re
        from django.conf import settings
        from .job_search import searches

        for board in ("seek", "linkedin"):
            requests = list(searches(board))
            self.assertEqual(sum(p["results_wanted"] for p in requests), 80)
            self.assertEqual(len(requests), 8)
            for params in requests:
                self.assertEqual(params["hours_old"], 3 * 24)
                self.assertTrue(re.search(settings.JOB_TITLE_PATTERN, params["search_term"]))
        partial = pd.DataFrame([{"job_url": "https://www.linkedin.com/jobs/view/123/",
                                 "title": "Forward Deployed AI Engineer – Permanent, Fully Remote"}])
        partial.attrs["errors"] = {"linkedin": "HTTP 429: private request URL"}
        with patch("tracker.management.commands.import_jobspy.scrape_jobs", return_value=partial) as scrape:
            call_command("import_jobspy", site=["linkedin"])
            call_command("import_jobspy", site=["linkedin"])
        self.assertEqual(scrape.call_count, 1)
        self.assertEqual(Opportunity.objects.count(), 1)
        from .models import ImportRun
        from datetime import timedelta
        from django.utils import timezone
        run = ImportRun.objects.get(board="jobspy:linkedin")
        self.assertEqual(run.error, "HTTP 429")
        self.assertEqual(run.outcomes, {"123": "new: remote_check"})
        run.counts.pop("scheduled")  # The first production cooldown predates the cursor.
        run.finished = timezone.now() - timedelta(hours=25)
        run.save()
        with patch("tracker.management.commands.import_jobspy.scrape_jobs", return_value=partial) as scrape:
            call_command("import_jobspy", site=["linkedin"])
            self.assertEqual(scrape.call_args.kwargs["search_term"], "Platform Engineer remote")

    def test_conditional_remote_and_compute_duties(self):
        import re
        from django.conf import settings
        from .management.commands.import_jobspy import classify_row
        pattern = re.compile(settings.JOB_TITLE_PATTERN)
        row = {"title": "Platform Engineer", "location": "Australia", "description":
               "Permanent role. Sydney preferred, Australia remote considered. Hybrid working if near an office."}
        self.assertEqual(classify_row("linkedin", row, pattern), "remote_check")
        row["description"] += " Must attend the office."
        self.assertEqual(classify_row("linkedin", row, pattern), "filtered_remote")
        row.update(title="Staff Engineer, Compute Foundation", description="Build cloud compute infrastructure. "
                   "You would regularly work from home rather than a Stripe office. Full-time.")
        self.assertEqual(classify_row("linkedin", row, pattern), "tenure_check")

    def test_job_preferences_require_positive_evidence(self):
        import re
        from django.conf import settings
        from .job_search import title_matches, work_filter

        for title in ("DevOps/SRE", "Site Reliability Engineer – Cloud", "Cloud Support Engineer"):
            self.assertFalse(title_matches(title, re.compile(settings.JOB_TITLE_PATTERN)))
        row = {"title": "Cloud Engineer", "is_remote": True, "job_type": "fulltime", "location": "Australia"}
        self.assertEqual(work_filter("seek", row, "Permanent position"), "remote_check")
        self.assertEqual(work_filter("seek", row, "Fully remote. Full-time; permanent residents only"), "tenure_check")
        self.assertEqual(work_filter("seek", row, "6 month contract with potential for a permanent role"),
                         "filtered_employment")
        self.assertEqual(work_filter("seek", row, "Permanent role, 2 days a week in the office"), "filtered_remote")
        self.assertEqual(work_filter("linkedin", row, "Permanent position; support remote servers"), "filtered_remote")
        self.assertIsNone(work_filter("linkedin", row, "Permanent role, fully remote in Australia"))

    @override_settings(JOBSPY_SITES=(), LIVE_FEEDS=True, GREENHOUSE_IMPORT_ENABLED=False)
    @patch("tracker.management.commands.refresh_jobs.call_command")
    def test_refresh_uses_feeds_without_jobspy_or_mail(self, call):
        call_command("refresh_jobs")
        self.assertEqual([args.args[0] for args in call.call_args_list], ["discover_boards", "pilot_sources"])
        with self.settings(JOBSPY_SITES=("seek",)):
            call_command("refresh_jobs")
        call.assert_any_call("import_jobspy", site=["seek"])

    def test_incremental_search_resumes_without_repeating_completed_terms(self):
        from datetime import timedelta
        from django.utils import timezone
        import pandas as pd
        from .models import ImportRun

        now = timezone.now()
        for days, query in [(0, "DevOps Engineer"), (6, "Platform Engineer"), (90, "Cloud Engineer")]:
            ImportRun.objects.create(board="jobspy:seek", finished=now - timedelta(days=days),
                                     counts={"query": query, "scheduled": True})
        with patch("tracker.management.commands.import_jobspy.scrape_jobs", return_value=pd.DataFrame()) as scrape:
            call_command("import_jobspy", site=["seek"])
            call_command("import_jobspy", site=["seek"])
        calls = {c.kwargs["search_term"]: c.kwargs["hours_old"] for c in scrape.call_args_list}
        self.assertEqual(scrape.call_count, 7)
        self.assertNotIn("DevOps Engineer", calls)
        self.assertEqual(calls["Platform Engineer"], 7 * 24)
        self.assertEqual(calls["Cloud Engineer"], 60 * 24)

    @override_settings(LIVE_FEEDS=True, JOBSPY_SITES=())
    def test_coverage_distinguishes_failed_feeds_and_manual_searches(self):
        from django.utils import timezone
        from .models import ImportRun
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        ImportRun.objects.create(board="feed:lever", finished=timezone.now(), error="private diagnostic")
        page = self.client.get(reverse("search_settings"))
        self.assertContains(page, "Incomplete")
        self.assertContains(page, "Scheduled JobSpy searches: off")
        self.assertContains(page, "Search LinkedIn for Platform Engineer")
        self.assertNotContains(page, "private diagnostic")
        self.assertContains(self.client.get(reverse("admin:index")), "Lever employer listings")

    @patch("tracker.management.commands.discover_boards.urlopen")
    def test_suggestion_preserves_review_decision(self, fetch):
        import io
        job_fields = {"url": "https://www.seek.com.au/job/123", "title": "SRE", "company": "Example"}
        ingest("jobspy:seek", "123", job_fields)
        fetch.return_value = io.BytesIO(b'{"name":"Example"}')
        call_command("discover_boards")
        board = EmployerBoard.objects.get(slug="example")
        self.assertEqual(board.status, "suggested")
        self.assertEqual(board.evidence.company, "Example")
        board.status = "paused"
        board.save()
        call_command("discover_boards")
        self.assertEqual(fetch.call_count, 1)


class SavedAlertTests(TestCase):
    @override_settings(EMAIL_IMPORT_ENABLED=True)
    def test_upload_then_replay_preserves_closed_job(self):
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        url = reverse("import_alert")
        html = b"""Content-Type: text/html; charset=utf-8

        <a href="https://www.seek.com.au/job/123?tracking=private"><b>Platform Engineer</b></a>
        <a href="https://www.seek.com.au/job/123">Apply</a>
        <a href="https://www.linkedin.com/comm/jobs/view/123/?trk=test">DevOps Engineer</a>
        <a href="https://www.seek.com.au.invalid/job/1">Another role</a>"""
        self.assertEqual(self.client.post(url, {"message": SimpleUploadedFile("alert.eml", html)}).status_code, 302)
        job = Opportunity.objects.get(title="Platform Engineer")
        self.assertEqual(job.url, "https://www.seek.com.au/job/123")
        job.stage, job.close_reason, job.company = "closed", "not_interested", "Example"
        job.save()
        plain = b"Content-Type: text/plain\n\nhttps://seek.com.au/job/123?ref=replay"
        self.assertEqual(self.client.post(url, {"message": SimpleUploadedFile("alert.eml", plain)}).status_code, 302)
        job.refresh_from_db()
        self.assertEqual((job.stage, job.company, job.title), ("closed", "Example", "Platform Engineer"))
        self.assertEqual(Opportunity.objects.count(), 2)
        self.assertEqual(Revision.objects.count(), 2)
        response = self.client.post(url, {"message": SimpleUploadedFile("bad.eml", b"No job links")})
        self.assertContains(response, "No supported direct")


class ImportTests(TestCase):
    def test_ad_is_accessible_from_inbox_and_snapshot_is_readable(self):
        from .management.commands.import_greenhouse import snapshot

        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        raw = {"id": 1, "title": "Engineer", "absolute_url": "https://example.org/job/1",
               "location": {"name": "Australia"},
               "content": "&lt;h2&gt;Requirements&lt;/h2&gt;&lt;ul&gt;&lt;li&gt;Linux&lt;/li&gt;&lt;/ul&gt;"}
        fields = snapshot(raw, "Example")
        self.assertEqual(fields["description"], "Requirements\n\n• Linux")
        ingest("example", "1", fields)
        inbox = self.client.get(reverse("admin:tracker_opportunity_changelist"))
        self.assertContains(inbox, 'href="https://example.org/job/1"')
        self.assertNotContains(inbox, "/tracker/listing/")
        detail = self.client.get(reverse("admin:tracker_opportunity_change", args=[Opportunity.objects.get().pk]))
        self.assertContains(detail, "Saved ad snapshots (1)")
        self.assertContains(detail, "<p>• Linux</p>")

    def test_jobspy_and_alert_share_one_reviewed_opportunity(self):
        fields = {"url": "https://www.seek.com.au/job/123", "title": "Platform Engineer"}
        ingest("alert:seek", "123", fields)
        Opportunity.objects.update(stage="earmarked")
        ingest("jobspy:seek", "123", dict(fields, company="Example", description="Original"))
        ingest("alert:seek", "123", dict(fields, title="View posting"))
        job = Opportunity.objects.get()
        self.assertEqual((job.stage, job.title, job.description), ("earmarked", "Platform Engineer", "Original"))
        self.assertEqual(job.listings.count(), 2)

    def test_replay_and_amendment_preserve_review(self):
        fields = dict(title="Platform Engineer", company="Example", url="https://example.org/1",
                      location="Remote, Australia", description="Original text")
        self.assertEqual(ingest("example", "1", fields), "new")
        job = Opportunity.objects.get()
        job.stage = "earmarked"
        job.notes = "Ask about on-call"
        job.save()
        self.assertEqual(ingest("example", "1", fields), "unchanged")
        self.assertEqual(ingest("example", "1", dict(fields, description="Amended")), "changed")
        ingest("example", "2", dict(fields, url="https://example.org/2"))
        job.refresh_from_db()
        self.assertEqual((job.stage, job.notes), ("earmarked", "Ask about on-call"))
        self.assertEqual(job.description, "Amended")
        self.assertEqual(Revision.objects.filter(listing__job=job).count(), 2)
        self.assertEqual(Opportunity.objects.count(), 2)


class ClosureTests(TestCase):
    def test_application_pipeline_and_outcomes(self):
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        job = Opportunity.objects.create(company="Example", title="Engineer", stage="earmarked")
        detail = reverse("admin:tracker_opportunity_change", args=[job.pk])
        data = {"company": job.company, "title": job.title, "priority": 3, "eligibility": "unknown",
                "listings-TOTAL_FORMS": 0, "listings-INITIAL_FORMS": 0}
        for stage in ("preparing", "applied", "screening", "interviewing"):
            self.assertEqual(self.client.post(detail, dict(data, stage=stage)).status_code, 302)
        self.assertContains(self.client.post(detail, dict(data, stage="closed_lost", close_reason="job_offer")),
                            "Choose a reason")
        self.assertEqual(self.client.post(detail, dict(data, stage="closed_won")).status_code, 302)
        job.refresh_from_db()
        self.assertEqual((job.stage, job.close_reason), ("closed_won", "job_offer"))
        self.assertEqual(self.client.post(detail, dict(data, stage="closed_lost", close_reason="offer_declined",
                                                       close_note="Travel requirement")).status_code, 302)
        history = self.client.get(reverse("admin:tracker_opportunity_history", args=[job.pk]))
        for event in ("Stage changed to Applied", "Closed Won: Job Offer",
                      "Closed Lost: Offer Declined by Me — Travel requirement"):
            self.assertContains(history, event)

    def test_close_refresh_and_reopen_keep_history(self):
        user = get_user_model().objects.create_superuser("reviewer")
        self.client.force_login(user)
        fields = dict(title="Engineer", company="Example", url="https://example.org/1",
                      location="Australia", description="Original")
        ingest("example", "1", fields)
        job = Opportunity.objects.get()
        detail = reverse("admin:tracker_opportunity_change", args=[job.pk])
        data = {"stage": "closed", "priority": 3, "eligibility": "unknown",
                "close_note": "Office attendance required", "listings-TOTAL_FORMS": 1,
                "listings-INITIAL_FORMS": 1}
        self.assertContains(self.client.post(detail, data), "Choose a reason")
        data["close_reason"] = "not_suitable"
        self.assertEqual(self.client.post(detail, data).status_code, 302)
        ingest("example", "1", dict(fields, description="Updated"))
        job.refresh_from_db()
        self.assertEqual(job.stage, "closed")
        self.assertEqual(job.close_reason, "not_suitable")
        self.assertEqual(self.client.post(reverse("admin:tracker_opportunity_delete", args=[job.pk])).status_code, 403)
        self.assertEqual(self.client.post(detail, dict(data, stage="inbox")).status_code, 302)
        job.refresh_from_db()
        self.assertEqual((job.stage, job.close_note, job.close_reason), ("inbox", "", ""))
        history = self.client.get(reverse("admin:tracker_opportunity_history", args=[job.pk]))
        self.assertContains(history, "Closed: Not Suitable — Office attendance required")
