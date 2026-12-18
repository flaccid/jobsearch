from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Opportunity
from .qualification import assess_post, extract


class QualificationTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        self.url = reverse("qualify")
        self.data = dict(url="https://www.linkedin.com/jobs/view/cloud-engineer-123/?trackingId=test",
                         title="Cloud Engineer", company="Company", location="Australia",
                         description="Fully remote. Permanent role.", action="paste")

    @patch("tracker.qualify_view.fetch_post")
    def test_qualification_expires_at_source_deadline(self, fetch):
        end = timezone.now() + timedelta(minutes=5)
        fetch.return_value = dict(self.data, expires=end.isoformat())
        data = dict(self.data, action="analyse")
        preview = self.client.post(self.url, data)
        confirm = {"action": "import", "token": preview.context["token"]}
        with patch("tracker.qualify_view.time.time", return_value=end.timestamp()):
            self.assertContains(self.client.post(self.url, confirm), "no longer current")
        self.assertFalse(Opportunity.objects.exists())
        self.client.post(self.url, confirm)
        self.assertEqual(Opportunity.objects.get().listings.get().expires_at, end)

    @patch("tracker.qualify_view.fetch_post")
    def test_independent_seek_previews_in_multiple_tabs(self, fetch):
        first, second = [self.client.post(self.url, dict(self.data, url=f"https://www.seek.com.au/job/{key}"))
                         for key in (123, 456)]
        self.assertFalse(Opportunity.objects.exists())
        for preview, key in [(first, "123"), (second, "456")]:
            confirm = {"action": "import", "token": preview.context["token"]}
            job = self.client.post(self.url, confirm).context["job"]
            self.assertEqual(job.listings.get().external_id, key)
            self.assertContains(self.client.post(self.url, confirm), "no longer current")
        fetch.assert_not_called()

    def test_preview_confirm_and_duplicate(self):
        preview = self.client.post(self.url, self.data)
        self.assertContains(preview, "Yes, import")
        self.assertFalse(Opportunity.objects.exists())
        self.assertContains(self.client.post(self.url, {"action": "import", "token": "wrong"}), "no longer current")
        confirmed = self.client.post(self.url, {"action": "import", "token": preview.context["token"]})
        self.assertContains(confirmed, "Go to opportunity")
        job = Opportunity.objects.get()
        self.assertEqual((job.company, job.stage, job.url), ("Company", "inbox", "https://www.linkedin.com/jobs/view/123/"))
        self.assertContains(self.client.post(self.url, self.data), "Already in Opportunities")

    @patch("tracker.qualify_view.fetch_post", side_effect=ValueError("HTTP 429"))
    def test_active_extension_opens_canonical_job_without_server_request(self, fetch):
        response = self.client.post(self.url, dict(url=self.data["url"], action="analyse", browser_capture="enabled"))
        self.assertRedirects(response, "https://www.linkedin.com/jobs/view/123/", fetch_redirect_response=False)
        fallback = self.client.get(self.url, {"linkedin_job": "123"})
        self.assertNotContains(fallback, 'id="check-public-posting"')
        self.assertContains(fallback, "No public retry was made")
        fetch.assert_not_called()

    @patch("tracker.qualify_view.fetch_post", side_effect=ValueError("HTTP 429"))
    def test_blocked_and_nonmatch(self, fetch):
        self.assertContains(self.client.post(self.url, {"action": "analyse", "url": self.data["url"]}), "Open this LinkedIn posting")
        self.assertNotContains(self.client.post(self.url, dict(self.data, title="Cloud Support Engineer")), "Yes, import")
        self.assertContains(self.client.post(self.url, {"action": "analyse", "url": "https://example.org/job"}), "Use a direct")
        self.assertEqual(fetch.call_count, 1)

    def test_client_work_blocks_import_with_evidence(self):
        for title, duty, evidence in [
            ("Cloud Engineering Consultant", "", "Consultant"),
            ("Cloud Engineer", "A client-facing role.", "client-facing role"),
            ("Platform Engineer", "Work directly with customers.", "Work directly with customers"),
            ("Platform Engineer", "Lead client workshops.", "Lead client workshops"),
        ]:
            with self.subTest(title=title, duty=duty):
                row = dict(self.data, title=title, description=self.data["description"] + " " + duty)
                outcome, blockers, _ = assess_post(row)
                self.assertEqual(outcome, "rejected")
                self.assertIn(("Consulting or client-facing work",
                               f"“{evidence}” indicates consulting or direct work with clients."), blockers)

    def test_internal_engineering_is_not_client_work(self):
        row = dict(self.data, company="Example Consulting", description=self.data["description"] + """
About us
We deliver consulting services and work with clients.
Responsibilities
Build customer-facing APIs. This is not a client-facing role.
Prior consulting experience is a plus.
Similar jobs
Work directly with clients.""")
        self.assertEqual(assess_post(row)[0], "inbox")

    def test_hourly_pay_blocks_import_even_for_full_time_roles(self):
        for rate in ("$95.50 per hour", "US$60–$80/hr", "100 AUD/h", "$90 ph", "Hourly rate negotiable"):
            with self.subTest(rate=rate):
                response = self.client.post(self.url, dict(self.data, job_type="Full-time",
                                            description=f"Fully remote. {rate}"))
                self.assertContains(response, "indicates hourly pay")
                self.assertNotContains(response, "Yes, import")

    def test_hourly_pay_scope(self):
        row = dict(self.data, description="Fully remote. Permanent role. $160k annually, 38 hours per week.\n"
                   "Monitor hourly backups.\nSimilar jobs\nCloud Engineer $80/hr")
        self.assertEqual(assess_post(row)[0], "inbox")
        self.assertEqual(assess_post(dict(row, title="Cloud Engineer | $85 an hour"))[0], "rejected")

    def test_jsonld_extraction(self):
        raw = '''<script type="application/ld+json">{"@graph":[{"@type":"JobPosting","title":"Cloud Engineer",
                 "description":"<p>Permanent role</p>","employmentType":"FULL_TIME","jobLocationType":"TELECOMMUTE",
                 "baseSalary":{"value":{"unitText":"HOUR","value":80}},
                 "hiringOrganization":{"name":"Company"},"applicantLocationRequirements":{"name":"AU"}}]}</script>'''
        row = extract(raw, "linkedin")
        self.assertEqual((row["location"], row["company"], row["remote"]), ("Australia", "Company", True))
        self.assertEqual(assess_post(row)[0], "rejected")

    def test_linkedin_platform_without_engineer_and_separate_badges(self):
        raw = """<div class="top-card-layout"><h1>Snr MLE Platform - $1.1bil AI Startup</h1>
                 <span class="topcard__flavor--bullet">Australia</span><span>Remote</span></div>
                 <li class="description__job-criteria-item"><h3>Employment type</h3>
                 <span class="description__job-criteria-text">Full-time</span></li>
                 <div class="show-more-less-html__markup">Build ML systems.</div>"""
        row = extract(raw, "linkedin")
        outcome, blockers, reminders = assess_post(row)
        self.assertEqual(outcome, "remote_check")
        self.assertFalse(blockers)
        self.assertEqual([label for label, _ in reminders], ["Permanent employment", "Remote work"])
        self.assertIn("likely permanent", reminders[0][1])
        preview = self.client.post(self.url, dict(self.data, title=row["title"], location="Australia",
                                   job_type="full-time", description="LinkedIn workplace: remote (Fully remote)."))
        self.assertContains(preview, "Eligible to import into Remote considered")
        self.assertContains(preview, "Only a workplace label")
        self.assertContains(preview, "Yes, import")

    def test_lists_all_blockers_instead_of_stopping_at_support_title(self):
        response = self.client.post(self.url, dict(self.data, title="DevOps Support Specialist (Western AU)",
                                    posted="2000-01-01", location="New Zealand", job_type="Contract",
                                    description="Hybrid working arrangements."))
        for evidence in ("Outside your 60-day window", "New Zealand", "title contains “Support”",
                         "employment type is “Contract”", "“Hybrid working” conflicts"):
            self.assertContains(response, evidence)
        self.assertNotContains(response, "Yes, import")

    def test_full_time_is_a_reminder_even_when_other_criteria_block_import(self):
        response = self.client.post(self.url, dict(self.data, title="Azure Developer- AU citizen with security clearance",
                                    job_type="Full-time", description="Hybrid work arrangement."))
        self.assertEqual([label for label, _ in response.context["blockers"]], ["Role family", "Remote work"])
        self.assertEqual([label for label, _ in response.context["reminders"]], ["Permanent employment"])
        self.assertContains(response, "To confirm — does not prevent import")
        self.assertNotContains(response, "Yes, import")

    def test_conditional_remote_and_unknown_tenure_are_both_reported(self):
        response = self.client.post(self.url, dict(self.data, job_type="Full-time",
                                    description="Australia remote considered."))
        self.assertContains(response, "likely permanent")
        self.assertContains(response, "fully remote work needs confirmation")
        self.assertContains(response, "Yes, import")

    def test_hiring_and_overlap_evidence_survives_import_and_review(self):
        data = dict(self.data, description="Fully remote. Permanent role. Candidates must be based in the US. "
                    "Four hours of overlap with Pacific time required. Build cloud provisioning APIs.")
        preview = self.client.post(self.url, data)
        self.assertContains(preview, "must be based in the US")
        self.assertContains(preview, "Four hours of overlap with Pacific time required")
        self.client.post(self.url, {"action": "import", "token": preview.context["token"]})
        job = Opportunity.objects.get()
        self.assertEqual(job.stage, "remote_check")
        detail = self.client.get(reverse("admin:tracker_opportunity_change", args=[job.pk]))
        self.assertContains(detail, "Why this matches")
        self.assertContains(detail, "Confirm the required hours from Australia")
        self.assertContains(detail, "Check Australian hiring eligibility")
        self.assertContains(detail, "Engineering duties:")

    def test_remote_geography_and_hours_are_reviewed_in_context(self):
        for location, terms, expected in (
            ("APAC", "APAC remote.", "remote_check"),
            ("Australia (Fully remote)", "Build platform tools.", "remote_check"),
            ("", "Fully remote.", "remote_check"),
            ("APAC", "Fully remote anywhere in Australia.", "inbox"),
            ("Australia", "Fully remote. US only.", "remote_check"),
            ("Australia", "Fully remote. We cannot hire in Australia.", "remote_check"),
            ("Sydney", "Fully remote. Work US business hours.", "remote_check"),
            ("Melbourne", "Fully remote. Core hours 09:00 to 15:00 UTC+1.", "remote_check"),
            ("Australia", "Fully remote. Time zone: UTC-8.", "remote_check"),
            ("Australia", "Fully remote. No overlap with Pacific time required.", "inbox"),
            ("Australia", "Fully remote. Our distributed team spans time zones.", "inbox"),
            ("Australia", "Fully remote.\nSimilar jobs\nUS only. Must work Pacific hours.", "inbox"),
            ("Australia", "Fully remote. Must attend the office. US hours required.", "rejected"),
        ):
            with self.subTest(location=location, terms=terms):
                row = dict(self.data, location=location, description="Permanent role. " + terms)
                self.assertEqual(assess_post(row)[0], expected)

    def test_requires_permission(self):
        self.client.force_login(get_user_model().objects.create_user("staff", is_staff=True))
        self.assertEqual(self.client.post(self.url, self.data).status_code, 403)

    def test_national_systems_role_with_local_hub_attendance(self):
        text = ("LinkedIn workplace: hybrid (Hybrid work arrangement).\n"
                "This role is available to candidates across Australia. If you are local to our Sydney hub "
                "you will be expected to be in office minimum twice per week on one of our Anchor Days.\n"
                "Hybrid work environment, with expectation for local Clions to be in office minimum twice per week.")
        data = dict(self.data, title="Senior Systems Engineer", job_type="Full-time", description=text)
        response = self.client.post(self.url, data)
        self.assertContains(response, "Confirm you are outside the hub area")
        self.assertContains(response, "Yes, import")
        for description in (text + "\nAll employees must attend the office.", text.replace("across Australia", "in Sydney")):
            self.assertNotContains(self.client.post(self.url, dict(data, description=description)), "Yes, import")

    def test_tenure_terms_must_describe_the_vacancy(self):
        profile = "About the company\nWe offer permanent employment and contract-to-hire staffing services."
        for description, job_type, expected in [
            ("Fully remote.\n" + profile, "Full-time", "Eligible to import into Check if permanent"),
            (profile + "\nAbout the role\nFully remote. Permanent role.", "", "Yes, import"),
            (profile + "\nAbout the role\nFully remote. Contract-to-hire.", "Full-time", "indicates non-permanent employment"),
            ("Fully remote.\n" + profile + "\nThis position is contract-to-hire.", "", "indicates non-permanent employment"),
            ("Fully remote.\n" + profile, "Contract", "not permanent"),
        ]:
            with self.subTest(description=description, job_type=job_type):
                response = self.client.post(self.url, dict(self.data, description=description, job_type=job_type))
                self.assertContains(response, expected)
