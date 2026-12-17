import re
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .management.commands.import_jobspy import classify_row
from .models import Application, CareerRelease, Opportunity
from .pilot import assess
from .qualification import assess_post


class MatchingTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("reviewer")
        self.client.force_login(self.user)
        self.release = CareerRelease.objects.create(
            owner=self.user, resume=b"", cv=b"", checksums={},
            evidence=[{"tags": ["Terraform"], "sentence": "Private example."}],
        )
        self.base = {"company": "Example", "title": "Platform Engineer", "location": "Australia",
                     "description": "Fully remote. Permanent role. "}

    def test_duties_distinguish_infrastructure_from_ml_operations_across_sources(self):
        now = timezone.now()
        for title, duties, include in (
            ("MLOps Engineer", "Operate model training pipelines.", False),
            ("AI Engineer", "Maintain ML pipelines.", False),
            ("AI Engineer", "Operating ML pipelines on Kubernetes.", False),
            ("ML Engineer", "Manage ML pipelines and build GPU infrastructure.", True),
            ("Platform Engineer", "Build GPU clusters for MLOps teams.", True),
            ("Technical Lead", "Build an AI platform for inference.", True),
            ("Enterprise Architect", "Design cloud infrastructure.", True),
            ("Technical Lead", "Coordinate quarterly plans.", False),
            ("Cloud Support Engineer", "Build cloud infrastructure.", False),
        ):
            with self.subTest(title=title):
                ad = dict(self.base, title=title, description=self.base["description"] + duties)
                self.assertEqual(assess_post(ad)[0] == "inbox", include)
                for board in ("linkedin", "seek"):
                    self.assertEqual(classify_row(board, ad, re.compile(settings.JOB_TITLE_PATTERN)) == "inbox", include)
                pilot = dict(ad, au=True, text=ad["description"], url="https://example.org/1",
                             published=now.timestamp(), workplace="remote", tenure="Permanent")
                self.assertEqual(assess(pilot, now) == "review", include)

    def test_ranking_uses_private_approved_tags_duties_pay_freshness_and_priority(self):
        def add(name, text, **fields):
            return Opportunity.objects.create(**{**self.base, "company": name,
                                                 "description": self.base["description"] + text, **fields})

        duty = "Build an AI platform."
        pay = " Salary: $160k + super."
        matched = add("Relevant", duty + " Terraform.")
        paid = add("Paid", duty + pay)
        older = add("Earlier", duty)
        recent = add("Recent", duty)
        first = add("Priority", "Internal tools.", priority=1)
        add("Excluded", duty, eligibility="ineligible")
        add("Pending", duty, stage="remote_check")
        add("Closed", duty, stage="closed", close_reason="other")
        add("Wrong role", "Run ML pipelines.")
        CareerRelease.objects.create(owner=self.user, approved=False, resume=b"", cv=b"", checksums={},
                                     evidence=[{"tags": ["Internal"]}])
        url = reverse("ranked_jobs")
        response = self.client.get(url)
        self.assertEqual([row["job"] for row in response.context["page"]], [first, matched, paid, recent, older])
        self.assertNotContains(response, "Private example")
        self.client.force_login(get_user_model().objects.create_superuser("another"))
        other = self.client.get(url)
        self.assertEqual(other.context["page"][1]["job"], paid)
        self.assertNotContains(other, "Terraform")
        self.client.force_login(get_user_model().objects.create_user("staff", is_staff=True))
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_source_outcomes_keep_interviews_and_count_only_recorded_submissions(self):
        now = timezone.now()
        job = Opportunity.objects.create(**self.base, eligibility="remote_au", stage="applied")
        for key, board in enumerate(["feed:lever", "feed:lever", "jobspy:seek"]):
            job.listings.create(board=board, external_id=str(key), last_seen=now)
        Application.objects.create(job=job, release=self.release, submitted=now - timedelta(days=1), snapshot={})
        Opportunity.objects.create(**self.base, stage="applied")
        detail = reverse("admin:tracker_opportunity_change", args=[job.pk])
        data = {"priority": 3, "eligibility": "remote_au", "listings-TOTAL_FORMS": 0, "listings-INITIAL_FORMS": 0}
        for stage in ("interviewing", "screening", "interviewing", "closed_lost"):
            reason = "employer_declined" if stage == "closed_lost" else ""
            self.assertEqual(self.client.post(detail, dict(data, stage=stage, close_reason=reason)).status_code, 302)
        home = self.client.get(reverse("admin:index"))
        rows = {s["key"]: s for s in home.context["sources"]}
        self.assertEqual(rows[":manual"]["submitted"], 0)
        for key in ("feed:lever", "jobspy:seek"):
            row = rows[key]
            self.assertEqual((row["count"], row["qualified"], row["submitted"], row["interviews"]), (1, 1, 1, 1))
            self.assertEqual(row["reasons"], ["Declined by Employer: 1"])
