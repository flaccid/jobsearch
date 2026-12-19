import json
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .discovery import commit_batch, compare, save_batch
from .discovery_input import clean, parse_inputs
from .job_search import QUERIES
from .linkedin_feed import collect
from .models import Application, CareerRelease, DiscoveryBatch, Listing, Opportunity


def ad(key, **changes):
    return dict({"url": f"https://au.linkedin.com/jobs/view/role-{key}/?trk=private",
                 "company": "Example", "title": "Platform Engineer", "location": "Australia",
                 "description": "Permanent role. Fully remote in Australia. Build our Kubernetes platform."}, **changes)


class DiscoveryTests(TestCase):
    @patch("tracker.linkedin_feed.balance", return_value=350)
    @patch("tracker.linkedin_feed.requests.post")
    def test_daily_reuse_follows_sydney_midnight_but_budget_resets_at_utc_midnight(self, post, balance):
        post.return_value = Mock(status_code=200, headers={})
        post.return_value.json.return_value = {"data": [{"id": 42, "url": ad(42)["url"]}]}
        with TemporaryDirectory() as folder, patch("tracker.linkedin_feed.datetime", wraps=datetime) as clock:
            path = Path(folder) / "state.json"
            def run(stamp):
                clock.now.return_value = datetime.fromisoformat(stamp)
                return collect("key", 3, 1, path, daily_limit=1, daily=True)

            first = run("2026-12-18T12:58:00Z")
            self.assertEqual(run("2026-12-18T12:59:00Z")["credits_charged"], 0)
            with self.assertRaisesRegex(ValueError, "Daily limit"):
                run("2026-12-18T13:01:00Z")
            post.return_value.json.return_value = {"data": []}
            second = run("2026-12-19T00:01:00Z")
            self.assertNotEqual(first["fetched_at"], second["fetched_at"])
            self.assertTrue(run("2026-12-19T01:00:00Z")["reused"])
            self.assertEqual(post.call_count, 2)
            self.assertEqual(balance.call_count, 2)

    def setUp(self):
        self.user = get_user_model().objects.create_superuser("reviewer")
        self.client.force_login(self.user)
        self.url = reverse("discovery")

    @patch("requests.sessions.Session.request", side_effect=AssertionError("Must be offline"))
    def test_saved_cards_are_not_executed_or_fetched(self, network):
        html = b"""<link rel="canonical" href="https://www.linkedin.com/jobs/search/?keywords=Platform+Engineer">
                   <li><a class="base-card__full-link" href="/jobs/view/123?trk=private"></a>
                   <h3 class="base-search-card__title">Platform Engineer</h3>
                   <h4 class="base-search-card__subtitle">Example</h4></li>
                   <script>alert(1)</script><img src="https://example.invalid/tracking">"""
        payload = parse_inputs([html, b"https://www.linkedin.com/jobs/search/?currentJobId=123"])
        self.assertEqual((len(payload["jobs"]), payload["seen"]), (1, 2))
        self.assertEqual(payload["jobs"][0]["company"], "Example")
        self.assertEqual(payload["queries"], ["Platform Engineer"])
        self.assertNotIn("private", json.dumps(payload))
        self.assertEqual(compare(payload["jobs"], self.user)[0]["decision"], "needs_details")
        with self.assertRaises(ValueError):
            parse_inputs([b"https://www.linkedin.com.evil.invalid/jobs/view/123"])

    def test_normalized_title_and_description_are_evidence_not_merges(self):
        description = " ".join(f"detail{i}" for i in range(90))
        other = Opportunity.objects.create(title="Platform Engineer (Fully Remote)", company="Example Pty Ltd",
                                           description=description, stage="applied")
        rows = compare([clean(ad(1)), clean(ad(2, title="Developer", description=description[:400]))], self.user)
        self.assertEqual([r["decision"] for r in rows], ["possible_duplicate"] * 2)
        self.assertIn("overlap", rows[1]["matches"][0]["reason"])
        self.assertEqual(rows[0]["matches"][0]["pk"], other.pk)
        other.description = "Job requisition: ABC123"
        other.save()
        self.assertEqual(compare([clean(ad(3, requisition="ABC456"))], self.user)[0]["decision"], "new")

    def test_exact_identity_including_closed_and_private_application_destinations(self):
        job = Opportunity.objects.create(company="Original", title="Old", stage="closed", close_reason="other")
        Listing.objects.create(job=job, board="jobspy:linkedin", external_id="23", last_seen=timezone.now())
        owner = get_user_model().objects.create_superuser("another")
        release = CareerRelease.objects.create(owner=owner, resume=b"", cv=b"", checksums={})
        destination = "https://job-boards.eu.greenhouse.io/example/jobs/123"
        Application.objects.create(job=job, release=release, destination=destination, snapshot={})
        row = clean(ad(24, apply_url=destination + "?trk=1234"))
        self.assertEqual(compare([row], self.user)[0]["decision"], "new")
        for candidate in (clean(ad(23)), row):
            result = compare([candidate], owner)[0]
            self.assertEqual(result["decision"], "existing")
            self.assertEqual(result["matches"][0]["stage"], "Closed")

    def test_batch_approval_is_scoped_atomic_and_rechecked(self):
        records = [ad(10), ad(11, company="Other"), ad(12), ad(13, title="Support Engineer")]
        batch = save_batch(self.user, parse_inputs([json.dumps(records).encode()]))
        rows = compare(batch.payload["jobs"], self.user)
        self.assertEqual([r["decision"] for r in rows], ["new", "new", "possible_duplicate", "excluded"])
        other = get_user_model().objects.create_superuser("another")
        with self.assertRaises(ValueError):
            commit_batch(other, str(batch.token), {"10"}, set())
        Opportunity.objects.create(title="Changed", url=clean(records[1])["url"])
        with self.assertRaises(ValueError):
            commit_batch(self.user, str(batch.token), {"10", "11"}, set())
        self.assertFalse(Listing.objects.exists())
        DiscoveryBatch.objects.update(created=timezone.now() - timedelta(days=2))
        with self.assertRaises(ValueError):
            commit_batch(self.user, str(batch.token), {"10"}, set())

    def test_web_preview_enrichment_and_import(self):
        page = self.client.post(self.url, {"action": "preview", "results": ad(123)["url"]}, follow=True)
        self.assertContains(page, "Needs details")
        first = page.context["batch"].token
        page = self.client.post(self.url, {"action": "details", "id": "123", "token": first, **ad(123)}, follow=True)
        self.assertContains(page, "Import selected")
        self.assertFalse(Opportunity.objects.exists())
        self.client.post(self.url, {"action": "import", "selected": "123", "token": first})
        self.assertFalse(Opportunity.objects.exists())
        page = self.client.post(self.url, {"action": "import", "selected": "123", "earmark": "123",
                                           "token": page.context["batch"].token}, follow=True)
        self.assertContains(page, "Already tracked")
        self.assertEqual(Opportunity.objects.get().stage, "earmarked")
        self.assertFalse(Application.objects.exists())
        self.client.force_login(get_user_model().objects.create_user("staff", is_staff=True))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_cli_default_read_only_then_explicit_import(self):
        def run(*args):
            out = StringIO()
            call_command("reconcile_jobs", *args, stdout=out)
            return json.loads(out.getvalue())
        with patch("sys.stdin.buffer.read", return_value=json.dumps([ad(42)]).encode()):
            preview = run("--input", "-", "--daily", "--dry-run")
            self.assertEqual(preview["counts"], {"new": 1})
            self.assertEqual(len(preview["searches"]), 8)
            self.assertFalse(DiscoveryBatch.objects.exists())
            saved = run("--user", "reviewer", "--input", "-", "--save")
        self.assertFalse(Opportunity.objects.exists())
        args = ("--user", "reviewer", "--commit", saved["token"], "--select", "42")
        self.assertEqual(run(*args)["imported"]["42"], Opportunity.objects.get().pk)
        with self.assertRaises(CommandError):
            run(*args)
        self.assertEqual(Listing.objects.count(), 1)

    @patch("tracker.linkedin_feed.balance", return_value=350)
    @patch("tracker.linkedin_feed.requests.post")
    def test_api_budget_and_untrusted_urls(self, post, balance):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "state.json"
        response = Mock(status_code=200, headers={})
        response.json.return_value = {"data": [
            {"id": 11, "job_title": "Platform Engineer", "company": "Example", "source_url": ad(1)["url"]},
            {"id": 12, "source_url": "https://unrelated.invalid/1"}], "metadata": {"total_results": 45}}
        post.return_value = response
        data = collect("private-key", 3, 1, path)
        self.assertEqual(data["credits_left"], 348)
        self.assertEqual(post.call_args.kwargs["json"]["limit"], 10)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(post.call_args.kwargs["json"]["job_title_or"], list(QUERIES))
        self.assertTrue(data["truncated"])
        self.assertEqual((len(data["jobs"]), data["skipped"]), (1, 1))
        self.assertNotIn("private", json.dumps(data))
        response.status_code = 429
        with self.assertRaisesRegex(ValueError, "HTTP 429"):
            collect("private-key", 3, 1, path)
        self.assertEqual(post.call_args.kwargs["json"]["limit"], 8)
        self.assertEqual(post.call_args.kwargs["json"]["job_id_not"], [11, 12])
        self.assertNotIn("private-key", path.read_text())
        self.assertEqual(json.loads(path.read_text())["last"], data)

    @patch("tracker.linkedin_feed.requests.get")
    @patch("tracker.linkedin_feed.requests.post")
    def test_provider_budget_and_checkpoint(self, post, get):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = {"credits_left": 2}
        post.return_value = Mock(status_code=200, headers={"X-Credits-Charged": "1", "X-Credits-Remaining": "1"})
        post.return_value.json.return_value = {"data": [{"id": 44, "url": ad(1)["url"]}]}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            first = collect("key", 3, 1, path)
            self.assertEqual(post.call_args.kwargs["json"]["limit"], 2)
            self.assertEqual(first["credits_left"], 1)
            post.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                collect("key", 3, 1, path, daily_limit=2)
            filters = post.call_args.kwargs["json"]
            self.assertEqual(filters["limit"], 1)
            self.assertEqual(filters["discovered_at_gte"], first["fetched_at"])
            with self.assertRaisesRegex(ValueError, "Daily limit"):
                collect("key", 3, 1, path, daily_limit=2)
            self.assertEqual(post.call_count, 2)

    @patch("tracker.linkedin_feed.balance", return_value=350)
    @patch("tracker.linkedin_feed.requests.post")
    def test_provider_filters_out_non_software_systems_before_billing(self, post, balance):
        post.return_value = Mock(status_code=200, headers={})
        post.return_value.json.return_value = {"data": []}
        with TemporaryDirectory() as folder:
            collect("key", 3, 1, Path(folder) / "state.json")
        filters = post.call_args.kwargs["json"]

        def excluded(title, text):
            words = set(title.casefold().split())
            return (any(set(term.casefold().split()) <= words for term in filters["job_title_not"])
                    or any(term.casefold() in text.casefold() for term in filters["job_description_contains_not"]))

        self.assertTrue(excluded("Systems Safety Engineer", ""))
        self.assertTrue(excluded("Systems Engineer", "Work on complex Defence capability programs."))
        self.assertTrue(excluded("Senior Systems Engineer", "Required: NV1 security clearance."))
        self.assertFalse(excluded("Systems Engineer", "Linux automation and defence in depth."))
        self.assertFalse(excluded("Senior Software Engineer - Data Platform", "Cloud infrastructure"))

    @patch("tracker.linkedin_feed.balance", return_value=350)
    @patch("tracker.linkedin_feed.requests.post")
    def test_next_day_drains_capped_results_before_advancing_cursor(self, post, balance):
        response = Mock(status_code=200, headers={})
        post.return_value = response
        response.json.side_effect = [
            {"data": [{"id": 100, "url": ad(1)["url"]}], "metadata": {"total_results": 2}},
            {"data": [{"id": 101, "url": ad(2)["url"]}], "metadata": {"total_results": 1}},
        ]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            first = collect("key", 3, 1, path, daily_limit=1)
            self.assertTrue(first["truncated"])
            state = json.loads(path.read_text())
            self.assertNotIn("since", state)
            state["day"] = "2025-01-01"
            path.write_text(json.dumps(state))
            second = collect("key", 1, 1, path, daily_limit=1)
            filters = post.call_args.kwargs["json"]
            self.assertEqual(filters["job_id_not"], [100])
            self.assertEqual(filters["posted_at_gte"], first["posted_from"])
            self.assertFalse(second["truncated"])
            self.assertEqual(json.loads(path.read_text())["since"], second["fetched_at"])
