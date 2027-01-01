import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from . import pilot
from .pilot_review import comparison_keys, observation
from .ingestion import ingest
from .models import Application, CareerRelease, EmployerBoard, Opportunity


class SourcePilotTests(TestCase):
    @patch.object(pilot, "DIRECTORIES", {"directory": "https://example.org/boards.csv"})
    @patch.object(pilot, "sleep")
    @patch.object(pilot, "fetch")
    def test_greenhouse_skips_missing_locations_and_continues_screening(self, fetch, sleep):
        jobs = [{"internal_job_id": 1}, {"internal_job_id": 2, "location": None},
                {"internal_job_id": 3, "location": {}}, {"internal_job_id": 4, "location": {"name": None}},
                {"internal_job_id": 5, "location": {"name": "Sydney, Australia"},
                 "title": "Platform Engineer", "absolute_url": "https://example.org/5"}]
        fetch.side_effect = [
            Mock(text="slug,ats\nfirst,greenhouse\nsecond,greenhouse"),
            Mock(**{"json.return_value": {"jobs": jobs}}),
            Mock(**{"json.return_value": {"name": "First"}}),
            Mock(**{"json.return_value": {"jobs": []}}),
        ]
        first, second = pilot.screen_boards(set(), {}, 4, set())
        self.assertEqual((first["total"], first["australian"], first["url"]), (5, 1, "https://example.org/5"))
        self.assertEqual(second["slug"], "second")

    @patch.object(pilot, "sleep")
    @patch.object(pilot, "fetch")
    def test_ashby_uses_listed_roles_and_secondary_locations(self, fetch, sleep):
        posting = dict(id="abc", title="Platform Engineer", location="Singapore", isListed=True,
                       jobUrl="https://jobs.ashbyhq.com/example/abc", employmentType="FullTime",
                       workplaceType="Remote", publishedAt=self.now.isoformat(),
                       descriptionPlain="Permanent role. Fully remote in Australia.",
                       secondaryLocations=[{"location": "Sydney", "address": None}])
        fetch.return_value.json.return_value = {"jobs": [posting, dict(posting, isListed=False)]}
        with self.settings(ASHBY_BOARDS={"example": "Example"}):
            job, = pilot.ashby()
        self.assertTrue(job["au"])
        self.assertEqual(job["company"], "Example")
        self.assertEqual(pilot.assess(job, self.now), "review")

    @patch.dict("os.environ", ADZUNA_APP_ID="test", ADZUNA_APP_KEY="test")
    @patch.object(pilot, "QUERIES", ("Cloud Engineer",))
    @patch.object(pilot, "sleep")
    @patch.object(pilot, "fetch")
    def test_adzuna_bounds_recovery_after_missed_runs(self, fetch, sleep):
        from datetime import timedelta
        fetch.return_value.json.return_value = {"results": []}
        for gap, expected in [(1, 3), (8, 9), (90, 60)]:
            list(pilot.adzuna(self.now.date() - timedelta(days=gap)))
            self.assertEqual(fetch.call_args.kwargs["max_days_old"], expected)

    @patch.dict("os.environ", ADZUNA_APP_ID="test", ADZUNA_APP_KEY="test")
    @patch.object(pilot, "QUERIES", ("Cloud Engineer",))
    @patch.object(pilot, "sleep")
    @patch.object(pilot, "fetch")
    def test_adzuna_missing_display_names_do_not_abort_the_page(self, fetch, sleep):
        posting = dict(id="1", redirect_url="https://example.org/1", title="Cloud Engineer",
                       created="2026-12-09T00:00:00Z", description="Permanent role, fully remote.")
        page = Mock()
        page.json.return_value = {"results": [
            dict(posting, company={}, location={"area": ["Australia", "Victoria"]}),
            dict(posting, id="2", company={"display_name": "Example"}, location={"display_name": "Sydney"}),
        ]}
        empty = Mock()
        empty.json.return_value = {"results": []}
        fetch.side_effect = [page, empty]
        jobs = list(pilot.adzuna())
        self.assertEqual([(j["company"], j["location"]) for j in jobs],
                         [("", "Australia, Victoria"), ("Example", "Sydney")])

    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.job = dict(id="42", url="https://jobs.lever.co/example/42", title="Backend Software Engineer",
                        company="Example", location="Australia", au=True, tenure="Full-time - Permanent",
                        workplace="remote", published=self.now.timestamp() - 60,
                        text="Build cloud provisioning APIs. Two days a week in the office, or fully remote anywhere in Australia.")

    def test_adzuna_hourly_rate_overrides_full_time_badge(self):
        title = "Remote AI Platform Engineering Expert"
        text = "The work is fully remote, fits around a full-time role, has no minimum hours"
        for heading, description in [(title + " — $150–$175/hr", text),
                                     (title, text + ", and pays $150–$175 per hour.")]:
            with self.subTest(heading=heading):
                job = dict(self.job, title=heading, text=description, tenure="full_time", workplace="")
                self.assertEqual(pilot.assess(job, self.now, allow_unknown_tenure=True), "filtered_employment")

    def test_himalayas_consulting_duties_override_full_time_remote(self):
        job = dict(self.job, title="Senior Forward Deployed Engineer (Sydney, AU)",
                   company="Capgemini Technology Services", tenure="Full Time")
        for duty in ("Advise C-level stakeholders and lead consulting engagements.",
                     "Coaching and adoption: coach client staff on the use of AI."):
            with self.subTest(duty=duty):
                self.assertEqual(pilot.assess(dict(job, text=duty), self.now), "filtered_client_work")

    def test_evidence_and_contradictions(self):
        self.assertEqual(pilot.assess(self.job, self.now), "review")
        for updates, reason in [
            ({"au": False}, "AU eligibility unconfirmed"),
            ({"au": False, "location": "APAC", "text": "Build cloud provisioning APIs. Fully remote."}, "remote_check"),
            ({"text": "Build cloud provisioning APIs. Fully remote. Must work US hours."}, "remote_check"),
            ({"text": "Build cloud provisioning APIs."}, "remote_check"),
            ({"title": "DevOps Support Engineer"}, "outside role families"),
            ({"tenure": "Full-time"}, "tenure_check"),
            ({"tenure": "Full_time Contract"}, "filtered_employment"),
            ({"tenure": ""}, "filtered_employment"),
            ({"workplace": "hybrid"}, "filtered_remote"),
            ({"text": self.job["text"] + " This is a hybrid role."}, "filtered_remote"),
            ({"expires": self.now.timestamp() - 1}, "expired"),
        ]:
            with self.subTest(reason=reason):
                self.assertEqual(pilot.assess(dict(self.job, **updates), self.now), reason)

    def test_refresh_corrects_deadline_without_reopening_or_importing_expired_jobs(self):
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        future = self.now.timestamp() + 3600
        past = self.now.timestamp() - 1
        with TemporaryDirectory() as tmp, self.settings(DATA=Path(tmp), LIVE_FEEDS=True), \
             patch.object(pilot, "lever", return_value=[]), patch.object(pilot, "himalayas") as feed, \
             patch.object(pilot, "adzuna", return_value=[]), patch.object(pilot, "screen_boards", return_value=[]):
            def refresh(*rows):
                feed.return_value = rows
                call_command("pilot_sources", publish=True, recheck_feeds=True)
                return Opportunity.objects.with_availability().get()

            job = refresh(dict(self.job, expires=future), dict(self.job, id="old", expires=past))
            report = next((Path(tmp) / "source-refresh").glob("????-??-??.json")).read_text()
            for field in ("url", "company", "title", "text", "location"):
                self.assertNotIn(self.job[field], report)
            self.assertEqual(job.url, self.job["url"])
            page = self.client.get(reverse("source_pilot"))
            self.assertContains(page, "Himalayas sightings are shown as counts only")
            self.assertEqual(page.context["comparison"]["rows"][1]["distinct"], 1)
            self.assertFalse(job.expired)
            self.assertEqual(job.listings.get().expires_at.timestamp(), future)
            job.stage = "earmarked"
            job.save()
            older = dict(self.job, published=self.now.timestamp() - 90 * 86400, text="Outdated ad")
            revised = refresh(dict(older, expires=future + 600))
            self.assertEqual(revised.listings.get().expires_at.timestamp(), future + 600)
            self.assertNotIn("Outdated ad", revised.description)
            self.assertTrue(refresh(dict(self.job, expires=past)).expired)
            self.assertTrue(refresh(dict(older, expires=future)).expired)
            self.assertTrue(refresh(self.job).expired)
            self.assertNotContains(self.client.get(reverse("source_pilot")), self.job["url"])
            job = refresh(dict(self.job, expires=future))
            self.assertFalse(job.expired)
            self.assertEqual(job.stage, "earmarked")
            self.assertEqual(job.listings.get().revisions.count(), 1)

    def test_replay_keeps_pilot_separate(self):
        with TemporaryDirectory() as directory, patch.object(pilot, "lever", return_value=[self.job]*2) as lever, \
             patch.object(pilot, "himalayas", return_value=[]), patch.object(pilot, "adzuna", return_value=[]), \
             patch.object(pilot, "screen_boards", return_value=[{"slug": "example", "australian": 1}]):
            boards_before = EmployerBoard.objects.count()
            for _ in range(2):
                call_command("pilot_sources", directory=Path(directory))
            report = json.loads(next(Path(directory).glob("????-??-??.json")).read_text())
            self.assertEqual(len(report["sources"]["lever"]["candidates"]), 1)
            self.assertEqual(lever.call_count, 1)
            self.assertEqual(EmployerBoard.objects.count(), boards_before)
            self.assertFalse(Opportunity.objects.exists())

    def test_window_includes_partial_days_and_later_baseline_without_leaking_submissions(self):
        user = get_user_model().objects.create_superuser("applicant")
        self.client.force_login(user)
        a = {"id": "42", "url": self.job["url"], "company": "Example", "title": "Engineer"}
        b = dict(a, id="2", url="https://example.org/2", title="Other")
        c = dict(a, id="x"*120, url="https://example.org/3", title="Unique")
        ingest("feed:himalayas", pilot.listing_id(c["id"]), {key: c[key] for key in ("company", "title", "url")})
        job = Opportunity.objects.get()
        job.eligibility = "remote_au"
        job.save()
        release = CareerRelease.objects.create(owner=user, resume=b"", cv=b"", checksums={})
        Application.objects.create(job=job, release=release, submitted=self.now, snapshot={})
        with TemporaryDirectory() as tmp, self.settings(DATA=Path(tmp), LIVE_FEEDS=True):
            directory = Path(tmp) / "source-refresh"
            directory.mkdir()

            def report(day, candidates, complete=True, baseline=None, minimized=False):
                data = {"date": day, "baseline_keys" if minimized else "baseline": baseline or [], "sources": {
                    "himalayas": {"complete": complete, "observations" if minimized else "candidates": candidates},
                }}
                (directory / f"{day}.json").write_text(json.dumps(data))

            report("2026-12-07", [dict(a, id="old")])
            report("2026-12-08", [a, b, c], False, baseline=[
                {"job__url": "https://example.org/4", "job__company": "EXAMPLE ", "job__title": "other"},
            ])
            report("2026-12-14", [observation(a), observation(c)], baseline=[
                comparison_keys(a["url"] + "/apply", "Other", "Other"),
            ], minimized=True)
            report("2026-12-15", [dict(a, id="future")])
            legacy = directory / "2026-12-08.json"
            original = legacy.read_bytes()
            self.assertNotContains(self.client.get(reverse("source_pilot"), {"date": legacy.stem}), a["url"])
            self.assertEqual(legacy.read_bytes(), original)
            url = reverse("source_pilot") + "?date=2026-12-14"
            page = self.client.get(url)
            self.assertContains(page, "Seven-day comparison")
            self.assertEqual(page.context["comparison"]["rows"][1], {
                "source": "himalayas", "complete": 1, "partial": 1, "missing": 5, "seen": 5,
                "distinct": 3, "exact": 1, "possible": 1, "unmatched": 1, "qualified": 1, "submitted": 1,
            })
            self.client.force_login(get_user_model().objects.create_superuser("viewer"))
            self.assertEqual(self.client.get(url).context["comparison"]["rows"][1]["submitted"], 0)

    def test_greenhouse_checks_duties_remote_and_tenure_before_queueing(self):
        regular = dict(self.job, tenure="Regular")
        for updates, expected in [
            ({}, "tenure_check"),
            ({"tenure": "Permanent"}, "review"),
            ({"tenure": "Fixed Term"}, "filtered_employment"),
            ({"text": "Build cloud provisioning APIs. Hybrid role."}, "filtered_remote"),
            ({"title": "Backend Support Engineer"}, "outside role families"),
            ({"text": "General feature development."}, "outside role families"),
        ]:
            with self.subTest(expected=expected):
                self.assertEqual(pilot.assess(dict(regular, **updates), self.now, allow_unknown_tenure=True), expected)
