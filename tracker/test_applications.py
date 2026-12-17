from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .ingestion import ingest
from .letter_pdf import letter_pdf
from .models import Application, CareerRelease, Opportunity, SavedAnswer


class ApplicationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("applicant")
        self.client.force_login(self.user)
        self.ad = dict(title="Platform Engineer", company="Example", location="Remote",
                       url="https://example.org/jobs/1", description="<p>Use Terraform and AWS.</p>")
        ingest("example", "1", self.ad)
        self.job = Opportunity.objects.get()
        self.url = reverse("application", args=[self.job.pk])
        self.detail = reverse("admin:tracker_opportunity_change", args=[self.job.pk])
        self.document = reverse("application_file", args=[self.job.pk, "document"])
        self.materials = reverse("career_release", args=[self.job.pk])

    def upload(self, resume=None):
        self.resume = letter_pdf("Resume") if resume is None else resume
        self.cv = letter_pdf("Full history")
        return self.client.post(self.materials, {
            "full_name": "Test Applicant", "source_commit": "abc1234",
            "resume": SimpleUploadedFile("resume.pdf", self.resume),
            "cv": SimpleUploadedFile("cv.pdf", self.cv),
            "examples": "AWS, Terraform | I built a test platform.\nGo | I wrote Go tools.",
        })

    def start(self):
        self.assertRedirects(self.upload(), self.url)
        data = {"action": "start", "available": "on", "release": CareerRelease.objects.get().pk}
        self.assertRedirects(self.client.post(self.url, data), self.url)
        self.assertRedirects(self.client.post(self.url, data), self.url)
        return Application.objects.get()

    def test_tailored_resume_review_history_and_privacy(self):
        draft = self.start()
        url = reverse("tailor", args=[self.job.pk])
        content = letter_pdf("Tailored platform experience")
        compare = self.client.post(url, {"version": 1, "action": "compare",
                                        "resume": SimpleUploadedFile("job.pdf", content)})
        self.assertContains(compare, "+Tailored platform experience")
        self.assertEqual(self.client.get(self.document).content, self.resume)
        item = draft.variants.get()
        preview = reverse("preview_variant", args=[self.job.pk, item.pk])
        approve = {"version": 1, "action": "approve", "checksum": item.sha256, "reviewed": "on",
                   "review_key": compare.context["review_key"]}
        self.assertEqual(self.client.post(url, {**approve, "checksum": "wrong"}).status_code, 409)
        self.assertRedirects(self.client.post(url, approve), self.url)
        self.assertEqual(self.client.post(url, approve).status_code, 409)
        self.assertEqual(self.client.get(self.document).content, content)
        self.assertEqual(CareerRelease.objects.get().resume, self.resume)
        self.assertRedirects(self.client.post(url, {"action": "master", "version": 2}), self.url)
        self.assertEqual(self.client.get(self.document).content, self.resume)
        self.assertEqual(draft.history.get(version=2).packet["checksum"], item.sha256)
        self.assertContains(self.client.get(self.url), preview)
        self.assertEqual(self.client.get(preview).content, content)
        self.client.force_login(get_user_model().objects.create_superuser("other-reviewer"))
        self.assertEqual(self.client.get(preview).status_code, 404)
        self.assertEqual(self.client.post(url, approve).status_code, 404)

    def test_email_evidence_is_manual_versioned_and_private(self):
        draft = self.start()
        event = {"action": "delivery", "version": 1, "outcome": "bounced", "evidence": "Private mail notice"}
        self.assertEqual(self.client.post(self.url, event).status_code, 409)
        self.assertRedirects(self.client.post(self.url, {"action": "record", "version": 1, "confirmed": "on",
                                                        "email_to": "jobs@example.org"}), self.url)
        self.assertContains(self.client.get(self.url), "Delivery unconfirmed")
        self.assertContains(self.client.post(self.url, {**event, "evidence": ""}), "This field is required")
        self.assertRedirects(self.client.post(self.url, event), self.url)
        self.assertEqual(self.client.post(self.url, event).status_code, 409)
        self.assertRedirects(self.client.post(self.url, {**event, "version": 2, "outcome": "delivered",
                                                        "evidence": "Employer reply"}), self.url)
        draft.refresh_from_db()
        self.assertEqual([e["outcome"] for e in draft.email_events], ["sent", "bounced", "delivered"])
        self.assertNotContains(self.client.get(self.detail), "Private mail notice")
        self.client.force_login(get_user_model().objects.create_superuser("different-reviewer"))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_expiry_removes_live_actions_but_preserves_packet_and_tracking(self):
        past = timezone.now() - timedelta(seconds=1)
        self.job.listings.update(expires_at=past)
        self.assertEqual(self.client.get(self.url).status_code, 409)
        self.assertNotContains(self.client.get(self.detail), self.job.url)
        self.assertNotContains(self.client.get(reverse("ranked_jobs")), self.job.title)
        inbox = reverse("admin:tracker_opportunity_changelist")
        self.assertNotContains(self.client.get(inbox), self.job.title)
        self.assertContains(self.client.get(inbox, {"stage__exact": "expired"}), self.job.title)
        self.assertEqual(self.client.get(reverse("admin:index")).context["open_count"], 0)
        self.job.listings.create(board="other", external_id="2", last_seen=past)
        self.assertContains(self.client.get(inbox), self.job.title)
        draft = self.start()
        self.job.listings.update(expires_at=past)
        page = self.client.get(self.url)
        self.assertNotContains(page, "Open application")
        self.assertIsNone(page.context["identity"])
        self.assertEqual(self.client.get(reverse("prefill_answers", args=[self.job.pk])).status_code, 404)
        self.assertEqual(self.client.get(self.document).status_code, 200)
        self.assertRedirects(self.client.post(self.url, {
            "action": "record", "confirmed": "on", "version": draft.version}), self.url)
        self.assertContains(self.client.get(inbox, {"stage__exact": "progress"}), self.job.title)

    def test_private_destination_outcomes_pin_host_and_deduplicate(self):
        draft = self.start()
        home = reverse("admin:index")
        issue = {"action": "issue", "version": 1, "kind": "manual", "host": "ignored.example"}
        self.assertEqual(self.client.post(self.url, {**issue, "kind": "confirmed"}).status_code, 400)
        self.assertEqual(self.client.post(self.url, {**issue, "version": 9}).status_code, 409)
        for kind in ("manual", "manual", "failure"):
            self.assertRedirects(self.client.post(self.url, {**issue, "kind": kind}), self.url)
        draft.refresh_from_db()
        self.assertEqual(draft.handoff_issues.count(), 2)
        self.assertEqual((draft.version, draft.job.stage, draft.submitted), (1, "preparing", None))
        edit = {"action": "save", "document": "resume", "version": 1, "destination": self.ad["url"] + "?token=secret"}
        self.assertRedirects(self.client.post(self.url, edit), self.url)
        self.assertRedirects(self.client.post(self.url, {**issue, "version": 2}), self.url)
        self.assertRedirects(self.client.post(self.url, {**edit, "version": 2,
            "destination": "https://jobs.lever.co/example/abc/apply"}), self.url)
        self.assertRedirects(self.client.post(self.url, {"action": "record", "confirmed": "on", "version": 3}), self.url)
        self.assertEqual(self.client.post(self.url, {**issue, "version": 3}).status_code, 409)
        page = self.client.get(home)
        self.assertNotContains(page, "token=secret")
        self.assertEqual(page.context["destinations"], [
            {"host": "example.org", "manual": 1, "failure": 1, "confirmed": 0},
            {"host": "jobs.lever.co", "manual": 0, "failure": 0, "confirmed": 1},
        ])
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertEqual(self.client.get(home).context["destinations"], [])
        self.assertEqual(self.client.post(self.url, issue).status_code, 403)

    def test_himalayas_application_link_survives_employer_destination_edits(self):
        source = "https://himalayas.app/companies/example/jobs/platform?utm_source=api"
        self.job.url = source
        self.job.save()
        listing = self.job.listings.get()
        listing.board = "feed:himalayas"
        listing.save()
        listing.revisions.create(snapshot={**self.ad, "url": source})
        self.start()
        destination = "https://jobs.lever.co/example/abc/apply"
        data = {"action": "save", "version": 1, "destination": destination, "document": "cv"}
        self.assertRedirects(self.client.post(self.url, data), self.url)
        page = self.client.get(self.url)
        self.assertContains(page, f'href="{source}"')
        self.assertNotContains(page, f'href="{destination}"')
        self.assertEqual(page.context["handoff"]["openUrl"], source)
        self.assertEqual(page.context["handoff"]["url"], destination)
        self.assertContains(self.client.get(self.detail), "Himalayas ↗")

    def test_destination_review_excludes_private_materials(self):
        self.job.description = "Job requisition ID: ABC-42. Use Terraform."
        self.job.save()
        draft = self.start()
        page = self.client.get(self.url)
        self.assertContains(page, 'id="destination-review"')
        self.assertNotContains(page, 'id="saved-handoff"')
        self.assertEqual(page.context["identity"], {
            "title": self.job.title, "company": self.job.company, "requisition": "ABC-42",
            "url": self.job.url, "version": draft.version,
        })
        self.job.description = "Different requisition"
        self.job.save()
        self.assertNotContains(self.client.get(self.url), 'id="destination-review"')

    def test_employer_checks_and_evidence_gaps(self):
        self.job.description = ("<p>Must maintain AWS and Kubernetes.</p><p>Address selection criteria.</p>"
                                "<p>Cover letter: maximum 3 words.</p><p>Upload your CV as DOCX, max 1 KB.</p>"
                                "<p>Cover letter minimum: 2 words.</p><p>Similar jobs</p><p>Cover letter: 1 word.</p>")
        self.job.save()
        draft = self.start()
        draft.letter = "I managed 42 confidential deployments."
        draft.save()
        page = self.client.get(self.url)
        self.assertNotContains(page, "limit of 2 words")
        self.assertNotContains(page, "limit of 1 words")
        for hint in ("Check evidence for: Kubernetes", "I built a test platform.", "3 words by 2",
                     "figures absent from approved examples: 42", "confidential information",
                     "Word document", "PDF exceeds 1 KB", "Address selection criteria"):
            self.assertContains(page, hint)
        draft.release.resume = b"%PDF-1.7\nbroken\n%%EOF"
        draft.release.save()
        self.assertContains(self.client.get(self.url), "Prefill paused")

    def test_sent_files_round_trip_and_access(self):
        from docx import Document

        draft = self.start()
        archive = reverse("archive_files", args=[self.job.pk])
        self.assertEqual(self.client.post(archive).status_code, 404)
        docx = self.client.get(reverse("application_file", args=[self.job.pk, "letter-docx"])).content
        self.assertEqual("\n\n".join(p.text for p in Document(BytesIO(docx)).paragraphs), draft.letter)
        data = {"action": "record", "confirmed": "on", "version": 1}
        invalid = [SimpleUploadedFile("notes.txt", b"Private"), SimpleUploadedFile("fake.pdf", b"%PDF-\n%%EOF")]
        self.assertContains(self.client.post(self.url, {**data, "files": invalid}), "Choose readable PDF")
        draft.refresh_from_db()
        self.assertIsNone(draft.submitted)
        self.assertFalse(draft.submitted_files.exists())
        files = [SimpleUploadedFile("letter.docx", docx), SimpleUploadedFile("edited.pdf", self.cv)]
        self.assertRedirects(self.client.post(self.url, {**data, "files": files}), self.url)
        for _ in range(2):
            self.assertRedirects(self.client.post(archive, {"files": SimpleUploadedFile("notes.txt", b"Private")}), self.url)
        self.assertEqual(draft.submitted_files.count(), 3)
        item = draft.submitted_files.get(filename="letter.docx")
        url = reverse("submitted_file", args=[self.job.pk, item.pk])
        response = self.client.get(url)
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(b"".join(response.streaming_content), docx)
        item.content = b"corrupt"
        item.save()
        self.assertEqual(self.client.get(url).status_code, 409)
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(archive).status_code, 404)

    def test_cancel_restore_is_private_and_versioned(self):
        draft = self.start()
        cancel = {"action": "cancel", "version": 1}
        self.assertRedirects(self.client.post(self.url, cancel), self.url)
        self.job.refresh_from_db()
        self.assertEqual(self.job.stage, "inbox")
        self.assertContains(self.client.get(self.detail), "View cancelled draft")
        page = self.client.get(self.url)
        self.assertContains(page, "Restore draft")
        self.assertNotContains(page, 'id="packet-editor"')
        self.assertEqual(self.client.get(reverse("prefill_answers", args=[self.job.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("suggest", args=[self.job.pk]), {"kind": "letter"}).status_code, 404)
        for action in ("verify", "save", "record", "cancel"):
            self.assertEqual(self.client.post(self.url, {"action": action, "version": 2, "confirmed": "on"}).status_code, 409)
        restore = {"action": "restore", "version": 2}
        self.client.force_login(get_user_model().objects.create_superuser("another"))
        self.assertEqual(self.client.post(self.url, restore).status_code, 403)
        self.client.force_login(self.user)
        self.assertRedirects(self.client.post(self.url, restore), self.url)
        self.assertEqual(self.client.post(self.url, cancel).status_code, 409)
        draft.refresh_from_db()
        self.assertEqual((draft.version, draft.cancelled, draft.job.stage), (3, None, "preparing"))
        self.assertEqual(draft.history.count(), 2)
        self.assertRedirects(self.client.post(self.url, {"action": "verify", "version": 3}), self.url)
        self.assertEqual(self.client.post(self.url, {"action": "cancel", "version": 4}).status_code, 409)

    def test_portal_changes_preserve_preceding_packets_and_files(self):
        draft = self.start()
        original = draft.letter
        self.assertRedirects(self.client.post(self.url, {"action": "save", "version": 1, "letter": "Second",
            "answers": "First answer", "document": "cv", "destination": self.job.url}), self.url)
        record = {"action": "record", "version": 2, "confirmed": "on", "final_letter": "Final",
                  "final_document": "resume", "replace_answers": "on", "final_answers": "Actual answer"}
        self.assertContains(self.client.post(self.url, record), "Tick the replacement option")
        self.assertEqual(draft.history.count(), 1)
        self.assertRedirects(self.client.post(self.url, {**record, "replace_letter": "on"}), self.url)
        draft.refresh_from_db()
        self.assertEqual((draft.letter, draft.answers, draft.version), ("Final", "Actual answer", 3))
        self.assertEqual(self.resume, self.client.get(self.document).content)
        self.assertEqual(draft.history.get(version=1).packet["letter"], original)
        prior = draft.history.get(version=2).packet
        self.assertEqual((prior["letter"], prior["document"], prior["answers"]), ("Second", "cv", "First answer"))
        self.assertEqual(prior["checksum"], draft.release.checksums["cv"])
        self.assertContains(self.client.get(self.url), "Version 2 · Portal edits recorded")
        self.assertEqual(self.client.post(self.url, {"action": "cancel", "version": 3}).status_code, 409)

    def test_remember_is_explicit_technical_only_and_forget_preserves_history(self):
        draft = self.start()
        bank = reverse("contacts")
        data = {"action": "save", "version": 1, "document": "resume", "destination": self.job.url,
                "questions-INITIAL_FORMS": "0", "questions-TOTAL_FORMS": "1", "questions-0-kind": "text",
                "questions-0-wording": "Describe your experience with AWS.", "questions-0-answer": "Private example",
                "questions-0-approved": "on", "questions-0-reuse": "remember"}
        for override in ({"questions-0-wording": "Do you require sponsorship?"}, {"questions-0-pay_basis": "AUD day rate"},
                         {"questions-0-approved": ""}):
            self.assertContains(self.client.post(self.url, {**data, **override}), "Check the screening questions")
        self.assertFalse(SavedAnswer.objects.exists())
        self.assertRedirects(self.client.post(self.url, data), self.url)
        saved = SavedAnswer.objects.get()
        self.assertEqual((saved.source_id, saved.source_version, saved.owner), (draft.pk, 2, self.user))
        self.assertContains(self.client.get(bank), "Private example")
        self.assertNotContains(self.client.get(reverse("prefill_answers", args=[self.job.pk])), "Private example")
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertNotContains(self.client.get(bank), "Private example")
        forget = {"action": "forget", "answer_id": saved.pk}
        self.assertRedirects(self.client.post(bank, forget), bank)
        self.assertTrue(SavedAnswer.objects.exists())
        self.client.force_login(self.user)
        data.update({"questions-INITIAL_FORMS": 1, "version": 2, "questions-0-reuse": "",
                     "questions-0-answer": "", "questions-0-wording": "Describe your experience with  aws."})
        self.assertRedirects(self.client.post(self.url, data), self.url)
        self.assertContains(self.client.get(self.url), "Use saved answer")
        self.assertRedirects(self.client.post(bank, forget), bank)
        self.assertFalse(SavedAnswer.objects.exists())
        self.assertNotContains(self.client.get(self.url), "Use saved answer")
        self.assertEqual(draft.history.get(version=2).packet["questions"][0]["answer"], "Private example")

    def test_conditional_screening_review_versions_and_validation(self):
        draft = self.start()
        data = {"action": "save", "destination": self.ad["url"], "document": "resume", "version": "1",
                "answers": "Existing free text", "questions-TOTAL_FORMS": "2", "questions-INITIAL_FORMS": "0",
                "questions-0-wording": "Any additional projects?", "questions-0-kind": "single",
                "questions-0-choices": "Yes\r\nNo", "questions-0-required": "on", "questions-0-answer": "No",
                "questions-0-approved": "on", "questions-1-wording": "How many?", "questions-1-kind": "number",
                "questions-1-parent": "1", "questions-1-when": "Yes", "questions-1-required": "on",
                "questions-1-limit": "2", "questions-1-page": "2", "questions-1-units": "projects"}
        self.assertRedirects(self.client.post(self.url, data), self.url)
        self.assertEqual(self.client.get(self.url).context["pending_questions"], [])
        draft.refresh_from_db()
        self.assertFalse(draft.questions[1]["active"])
        self.assertTrue(draft.questions[0]["approved"])
        data.update({"version": "2", "questions-INITIAL_FORMS": "2", "questions-0-answer": "Yes"})
        for invalid, message in [
            ({"questions-1-answer": "3x"}, "Enter a number"),
            ({"questions-1-answer": "100"}, "Shorten the answer"),
            ({"questions-0-answer": "Maybe"}, "Use the exact choices"),
            ({"questions-0-DELETE": "on"}, "Choose an earlier question"),
            ({"questions-TOTAL_FORMS": "1"}, "question list is incomplete"),
        ]:
            self.assertContains(self.client.post(self.url, {**data, **invalid}), message)
        self.assertRedirects(self.client.post(self.url, data), self.url)
        self.assertEqual(self.client.post(self.url, data).status_code, 409)
        page = self.client.get(self.url)
        self.assertContains(page, "Previously reviewed:")
        self.assertEqual(len(page.context["pending_questions"]), 2)
        draft.refresh_from_db()
        self.assertEqual(draft.questions[0]["previous"]["answer"], "No")
        self.assertEqual(draft.answers, "Existing free text")
        data.update({"version": "3", "questions-1-answer": "2", "questions-1-approved": "on"})
        self.assertRedirects(self.client.post(self.url, data), self.url)
        self.assertEqual(self.client.get(self.url).context["pending_questions"], [])
        self.assertRedirects(self.client.post(self.url, {"version": "4", "action": "record", "confirmed": "on"}), self.url)
        self.assertContains(self.client.get(self.url), "2 projects")
        self.assertEqual(self.client.post(self.url, {**data, "version": "4"}).status_code, 409)

    def test_private_full_page_archive_survives_listing_edits_and_repeat_backfill(self):
        from .ad_archive import capture

        self.job.url = "https://job-boards.greenhouse.io/example/jobs/123?source=referral"
        self.job.save()
        draft = self.start()
        archive = reverse("archived_ad", args=[self.job.pk])
        self.assertEqual(self.client.get(archive).status_code, 404)
        with self.settings(AD_RENDERER="http://renderer/capture"), patch("tracker.ad_archive.worker.submit") as submit:
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.url, {"action": "record", "version": draft.version, "confirmed": "on"})
            self.assertEqual(submit.call_args.args[1], draft.pk)
        self.job.description = "New listing"
        self.job.save(update_fields=["description"])
        self.assertContains(self.client.get(self.detail), archive)
        self.assertContains(self.client.get(archive), "Use Terraform and AWS.")
        png = BytesIO()
        Image.new("RGB", (1280, 4200), "white").save(png, "PNG")
        with self.settings(AD_RENDERER="http://renderer/capture"), patch("tracker.ad_archive.urlopen") as fetch:
            fetch.return_value.__enter__.return_value.read.side_effect = [OSError("private renderer URL"), png.getvalue()]
            with self.assertLogs("tracker.ad_archive", level="WARNING") as logs:
                self.assertFalse(capture(draft.pk, backfilled=False))
            self.assertNotIn("private renderer URL", str(logs.output))
            call_command("archive_ads")
            call_command("archive_ads")
            self.assertEqual(fetch.call_count, 2)
            self.assertNotIn(b"referral", fetch.call_args.args[0].data)
        self.assertContains(self.client.get(archive), "Backfilled")
        self.assertContains(self.client.get(archive + "?text=1"), "Use Terraform and AWS.")
        self.assertEqual(self.client.get(archive + "?image=download").content, png.getvalue())
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertNotContains(self.client.get(self.detail), archive)
        self.assertEqual(self.client.get(archive + "?image=view").status_code, 404)

    def test_default_triage_and_explicit_filters(self):
        url = reverse("admin:tracker_opportunity_changelist")
        for stage, reason in [("closed", "role_filled"), ("closed_lost", "employer_declined"),
                              ("closed_won", "job_offer"), ("applied", "")]:
            Opportunity.objects.create(company="Example", title=stage, stage=stage, close_reason=reason)

        def stages(**params):
            response = self.client.get(url, params)
            return {job.stage for job in response.context["cl"].result_list}

        self.assertEqual(stages(), {"inbox"})
        self.assertEqual(stages(q="Example"), {"inbox"})
        self.assertEqual(stages(stage__exact="open"), {"inbox", "applied"})
        self.assertEqual(stages(stage__exact="closed"), {"closed"})
        self.assertEqual(stages(stage__exact="all_closed"), {"closed", "closed_lost", "closed_won"})
        self.assertEqual(len(stages(stage__exact="all")), 5)
        self.assertEqual(stages(stage__exact="closed_won"), {"closed_won"})
        self.assertEqual(stages(close_reason__exact="employer_declined"), {"closed_lost"})
        self.assertEqual(stages(stage__exact="applied"), {"applied"})
        closed = self.client.get(url, {"stage__exact": "all_closed"})
        for label in ("Role Filled", "Declined by Employer", "Job Offer"):
            self.assertContains(closed, f'<td class="field-close_reason">{label}</td>', html=True)
        self.assertNotContains(self.client.get(url), 'class="field-close_reason"')

    def test_queue_counts_match_links_with_search_and_source(self):
        url = reverse("admin:tracker_opportunity_changelist")
        for stage in ("tenure_check", "remote_check", "earmarked", "preparing", "screening", "interviewing"):
            Opportunity.objects.create(company="Queue sample", title=stage, stage=stage)
        page = self.client.get(url, {"q": "Queue sample", "source": ":manual", "stage__exact": "screening"})
        queues = page.context["cl"].queues
        self.assertEqual([q["count"] for q in queues], [2, 2, 2, 6, 0, 6])
        for queue in queues:
            cl = self.client.get(url + queue["url"]).context["cl"]
            self.assertEqual(cl.result_count, queue["count"])
            self.assertEqual(cl.params["source"], ":manual")
            self.assertEqual(cl.query, "Queue sample")
            self.assertEqual([q["label"] for q in cl.queues if q["selected"]], [queue["label"]])

    def test_application_defaults_are_private_draft_reminders(self):
        self.start()
        contacts = reverse("contacts")
        data = dict(confirm="on", salary_policy="employer_first", availability="2w",
                    go_level="Intermediate", python_level="Advanced", javascript_level="Beginner")
        self.assertRedirects(self.client.post(contacts, data), contacts)
        draft = self.client.get(self.url)
        for text in ("employer’s range", "Availability: 2 weeks", "Go: Intermediate",
                     "Python: Advanced", "JavaScript: Beginner"):
            self.assertContains(draft, text)
        bank = self.client.get(reverse("prefill_answers", args=[self.job.pk])).json()
        self.assertFalse(data.keys() & bank.keys())
        self.client.post(contacts, {"action": "delete"})
        self.assertNotContains(self.client.get(self.url), "Private reminders")

    def test_private_prefill_requires_active_owned_draft(self):
        self.start()
        url = reverse("prefill_answers", args=[self.job.pk])
        contacts = reverse("contacts")
        data = {"first_name": "Alex", "email": "sample@example.org", "confirm": "on"}
        self.assertContains(self.client.post(contacts, {**data, "screening":
            "Describe your experience with AWS and salary expectations. | Example"}), "technical question")
        self.assertEqual(self.client.get(url).json(), {})
        self.assertRedirects(self.client.post(contacts, {**data, "screening":
            "Describe your experience with AWS. | I built test environments."}), contacts)
        bank = self.client.get(url).json()
        self.assertEqual(bank["first_name"], "Alex")
        self.assertEqual(bank["screening"]["describe your experience with aws."], "I built test environments.")
        self.assertNotContains(self.client.get(self.url), data["email"])
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.user)
        self.client.post(self.url, {"action": "verify", "version": 1})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_link_from_confirmation_preserves_note_and_uses_private_application_id(self):
        draft = self.start()
        note = "Confirmed (https://my.greenhouse.com/applications/456/?source=email#details)."
        self.assertRedirects(self.client.post(self.url, {"action": "record", "confirmed": "on",
                             "version": "1", "receipt": note}), self.url)
        draft.refresh_from_db()
        self.assertEqual(draft.receipt, note)
        self.assertEqual(draft.destination, self.ad["url"])
        self.assertEqual(self.client.get(self.url).context["dashboard"]["applicationId"], "456")
        self.assertFalse(draft.portal_status)

    def test_receipt_does_not_guess_a_tracking_id(self):
        from .applications import GREENHOUSE_LINK
        link = "https://my.greenhouse.io/applications/123"
        self.assertEqual(GREENHOUSE_LINK.findall(link), ["123"])
        for invalid in ["123", link + "/other", link + "abc", link + "0" * 20,
                        "https://my.greenhouse.io/dashboard", "https://example.org/?next=" + link,
                        "https://my.greenhouse.io.example.org/applications/123"]:
            self.assertFalse(GREENHOUSE_LINK.findall(invalid))
        draft = self.start()
        self.assertRedirects(self.client.post(self.url, {"action": "record", "confirmed": "on",
                             "version": "1", "receipt": f"{link} or {link}4"}), self.url)
        draft.refresh_from_db()
        self.assertFalse(draft.greenhouse_id)
        self.assertIsNotNone(draft.submitted)

    def test_confirm_detection_tracking_and_reminders(self):
        draft = self.start()
        draft.destination = "https://job-boards.eu.greenhouse.io/example/jobs/123"
        draft.save()
        page = self.client.get(self.url, {"detected": "1", "version": "1"})
        self.assertContains(page, "Possible submission detected")
        self.assertNotContains(self.client.get(self.url, {"detected": "1", "version": "2"}), "Possible submission detected")
        due = timezone.localdate() + timedelta(days=7)
        self.assertEqual(page.context["record"].initial["follow_up"], due)
        draft.refresh_from_db()
        self.assertIsNone(draft.submitted)
        self.assertRedirects(self.client.post(self.url, {"action": "record", "confirmed": "on",
                             "version": "1", "follow_up": due}), self.url)
        status = self.client.get(self.url, {"version": "1", "status": "review"})
        self.assertContains(status, 'id="dashboard-job"')
        self.assertEqual(status.context["tracking"].initial["portal_status"], "review")
        screening = self.client.get(self.url, {"version": "1", "status": "resume_screening"})
        self.assertContains(screening, '<option value="resume_screening" selected>Resume screening</option>', html=True)
        draft.refresh_from_db()
        self.assertFalse(draft.portal_status)
        url = reverse("admin:tracker_opportunity_changelist")
        self.assertContains(self.client.get(url, {"reminder": "week"}), self.job.title)
        change = {"action": "track", "version": "1", "portal_status": "review", "follow_up": timezone.localdate(),
                  "greenhouse_id": "https://my.greenhouse.io/applications/456"}
        invalid = self.client.post(self.url, {**change, "greenhouse_id": "https://example.org/applications/456"})
        self.assertIn("greenhouse_id", invalid.context["tracking"].errors)
        self.assertRedirects(self.client.post(self.url, change), self.url)
        self.assertContains(self.client.get(self.url), 'href="https://my.greenhouse.io/applications/456"')
        self.assertEqual(self.client.get(self.url).context["dashboard"]["applicationId"], "456")
        self.assertEqual(self.client.post(self.url, change).status_code, 409)
        draft.refresh_from_db()
        self.assertEqual(draft.portal_status, "review")
        self.assertEqual(LogEntry.objects.latest("pk").change_message, "Tracking updated.")
        self.assertEqual(draft.job.stage, "applied")
        self.assertContains(self.client.get(url), "1 application follow-up due")
        self.assertContains(self.client.get(url, {"reminder": "due"}), self.job.title)
        self.assertRedirects(self.client.post(self.url, {**change, "version": "2", "follow_up": ""}), self.url)
        self.assertNotContains(self.client.get(url), "1 application follow-up due")

    def test_review_pins_source_revision_even_when_ad_text_reverts(self):
        self.upload()
        preview = self.client.get(self.url)
        data = {"action": "confirm", "release": preview.context["release"].pk,
                "review_key": preview.context["review_key"], "available": "on",
                "destination": self.ad["url"], "document": "resume"}
        ingest("example", "1", {**self.ad, "description": "Temporary change"})
        ingest("example", "1", self.ad)
        self.assertEqual(self.client.post(self.url, data).status_code, 409)
        data["review_key"] = self.client.get(self.url).context["review_key"]
        self.assertRedirects(self.client.post(self.url, data), self.url)
        revision = self.job.listings.get().revisions.latest("pk")
        self.assertEqual(Application.objects.get().snapshot["sources"][0]["revision_id"], revision.pk)

    def test_cross_board_requisition_and_title_only_warnings_do_not_merge(self):
        self.job.description = "Requisition ID: ABC-123"
        self.job.save()
        other = Opportunity.objects.create(company="EXAMPLE", title="Cloud Engineer",
                                           description="Req #abc-123", stage="applied")
        self.assertContains(self.client.get(self.detail), "Same employer and requisition ABC-123")
        self.upload()
        self.assertContains(self.client.get(self.url), "Cloud Engineer")
        other.title = self.job.title
        other.description = "Req #abc-124"
        other.save()
        self.assertNotContains(self.client.get(self.detail), "Check for a duplicate")
        other.description = ""
        other.save()
        self.assertContains(self.client.get(self.detail), "Same employer and title only")
        self.assertEqual(Opportunity.objects.count(), 2)

    def test_portal_matches_use_only_own_destinations_and_block_misdirected_prefill(self):
        draft = self.start()
        draft.destination = "https://boards.greenhouse.io/example/jobs/123?gh_src=abc"
        draft.save()
        other = Opportunity.objects.create(company="Other", title="Cloud Engineer",
                                           url="https://job-boards.greenhouse.io/example/jobs/123/")
        detail = reverse("admin:tracker_opportunity_change", args=[other.pk])
        self.assertContains(self.client.get(detail), "Same posting URL")
        self.client.force_login(get_user_model().objects.create_superuser("viewer"))
        self.assertNotContains(self.client.get(detail), "Same posting URL")
        self.client.force_login(self.user)
        draft.snapshot["url"] = self.job.url = "https://job-boards.greenhouse.io/example/jobs/456"
        self.job.save()
        draft.save()
        page = self.client.get(self.url)
        self.assertContains(page, "different employer or posting")
        self.assertNotContains(page, 'id="saved-handoff"')
        draft.destination = self.job.url
        draft.save()
        self.assertContains(self.client.get(self.url), "Greenhouse · Prefill only")
        self.assertContains(self.client.get(self.url), 'id="saved-handoff"')

    def test_rippling_requires_exact_application_step(self):
        draft = self.start()
        token = "12345678-1234-1234-1234-123456789abc"
        form = f"https://ats.rippling.com/example/jobs/{token}/apply?jobBoardSlug=example&jobId={token}"
        for url in (form, form + "&step=profile", "https://jobs.lever.co/example/abc",
                    "https://job-boards.greenhouse.io.example.org/example/jobs/123"):
            draft.destination = url
            draft.save()
            self.assertNotContains(self.client.get(self.url), 'id="saved-handoff"')
        draft.destination = form + "&step=application"
        draft.save()
        self.assertContains(self.client.get(self.url), "Rippling · Prefill only")

    def test_review_before_saving(self):
        self.upload()
        page = self.client.get(self.url)
        self.assertContains(page, "Confirm and save draft")
        key = page.context["review_key"]
        suggest = reverse("suggest", args=[self.job.pk])
        data = {"review_key": key, "kind": "letter"}
        self.assertIn("test platform", self.client.post(suggest, data).json()["text"])
        data.update(action="confirm", release=page.context["release"].pk, available="on",
                    destination=self.ad["url"], document="cv", letter="My reviewed letter", answers="Example")
        self.job.description = "Updated AWS role"
        self.job.save()
        self.assertEqual(self.client.post(suggest, data).status_code, 409)
        self.assertEqual(self.client.post(self.url, data).status_code, 409)
        self.assertFalse(Application.objects.exists())
        data["review_key"] = self.client.get(self.url).context["review_key"]
        self.assertRedirects(self.client.post(self.url, data), self.url)
        draft = Application.objects.get()
        self.assertEqual((draft.document, draft.letter, draft.answers), ("cv", "My reviewed letter", "Example"))
        self.assertIsNone(draft.submitted)
        self.assertEqual(self.client.post(self.url, data).status_code, 409)

    def test_packet_to_manual_submission(self):
        self.assertContains(self.client.get(self.detail), self.url)
        self.assertContains(self.client.get(self.url), "Set up application materials")
        self.assertFalse(Application.objects.exists())
        draft = self.start()
        self.assertEqual(draft.job.stage, "preparing")
        self.assertIn("Platform Engineer position at Example", draft.letter)
        self.assertIn("I built a test platform.", draft.letter)
        self.assertNotIn("Go tools", draft.letter)
        self.assertEqual(self.resume, self.client.get(self.document).content)
        self.assertContains(self.client.get(self.detail), "Resume application")
        edit = {"action": "save", "version": "1", "document": "cv", "letter": "Reviewed letter",
                "destination": "https://example.org/apply/1", "answers": "Remote? Yes."}
        self.assertRedirects(self.client.post(self.url, edit), self.url)
        self.assertEqual(self.client.post(self.url, edit).status_code, 409)
        self.assertEqual(self.cv, self.client.get(self.document).content)
        letter = reverse("application_file", args=[self.job.pk, "letter"])
        self.assertEqual(self.client.get(letter).content, b"Reviewed letter")
        pdf_url = reverse("application_file", args=[self.job.pk, "letter-pdf"])
        self.assertContains(self.client.get(self.url), pdf_url)
        pdf = self.client.get(pdf_url)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertEqual(pdf["Content-Disposition"], 'attachment; filename="cover-letter.pdf"')
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
        self.assertContains(self.client.get(reverse("application_file", args=[self.job.pk, "print"])), "Reviewed letter")
        self.assertContains(self.client.get(self.url), "Manual handoff")
        self.assertNotContains(self.client.get(self.url), 'id="saved-handoff"')
        self.assertContains(self.client.get(self.url), "Remote? Yes.")
        record = {"action": "record", "version": "2", "receipt": "Reference 123", "follow_up": "2027-01-14"}
        self.assertContains(self.client.post(self.url, record), "This field is required")
        self.job.refresh_from_db()
        self.assertEqual(self.job.stage, "preparing")
        record["confirmed"] = "on"
        self.assertRedirects(self.client.post(self.url, record), self.url)
        self.assertContains(self.client.get(self.url), "Reference 123")
        self.assertNotContains(self.client.get(self.url), 'id="saved-handoff"')
        self.assertEqual(self.client.post(self.url, record).status_code, 409)
        self.job.refresh_from_db()
        self.assertEqual(self.job.stage, "applied")
        self.assertEqual(str(self.job.follow_up), "2027-01-14")
        self.assertEqual(LogEntry.objects.filter(change_message__startswith="Applied:").count(), 1)

    def test_uncertain_submission_freezes_handoff_until_verified(self):
        self.job.url = "https://jobs.lever.co/example/abc/apply"
        self.job.save()
        self.start()
        pause = {"action": "verify", "version": 1}
        self.assertRedirects(self.client.post(self.url, pause), self.url)
        self.assertEqual(self.client.post(self.url, pause).status_code, 409)
        page = self.client.get(self.url)
        self.assertContains(page, "Verify submission")
        self.assertNotContains(page, 'id="saved-handoff"')
        self.assertEqual(self.client.post(self.url, {"action": "save", "version": 2}).status_code, 409)
        resume = {"action": "resume", "version": 2}
        self.assertEqual(self.client.post(self.url, resume).status_code, 409)
        self.assertRedirects(self.client.post(self.url, {**resume, "checked": "yes"}), self.url)
        self.assertContains(self.client.get(self.url), 'id="saved-handoff"')
        self.assertRedirects(self.client.post(self.url, {**pause, "version": 3}), self.url)
        record = {"action": "record", "version": 4, "confirmed": "on", "receipt": "DEMO-001"}
        self.assertRedirects(self.client.post(self.url, record), self.url)
        self.assertEqual(self.client.post(self.url, record).status_code, 409)
        self.assertContains(self.client.get(self.url), "DEMO-001")
        self.assertIsNone(Application.objects.get().uncertain_since)

    def test_refresh_and_new_release_do_not_replace_draft(self):
        self.job.url = "https://jobs.lever.co/example/abc/apply"
        self.job.save()
        draft = self.start()
        self.assertContains(self.client.get(self.url), 'id="saved-handoff"')
        self.upload(letter_pdf("New release"))
        ingest("example", "1", {**self.ad, "description": "Different requirements"})
        self.assertContains(self.client.get(self.url), "The listing has changed")
        self.assertNotContains(self.client.get(self.url), 'id="saved-handoff"')
        self.assertEqual(draft.release.resume, self.client.get(self.document).content)
        draft.refresh_from_db()
        self.assertEqual(draft.snapshot["description"], self.ad["description"])
        self.assertEqual(draft.snapshot["sources"][0]["external_id"], "1")
        with self.assertRaises(CommandError):
            call_command("reset_jobs", confirm=True)

    def test_private_access_and_closed_jobs(self):
        self.assertContains(self.upload(b"not a pdf"), "Choose a PDF")
        self.assertFalse(CareerRelease.objects.exists())
        self.start()
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(self.document).status_code, 404)
        self.client.force_login(self.user)
        self.job.stage, self.job.close_reason = "closed", "role_filled"
        self.job.save()
        self.assertEqual(self.client.post(self.url, {"action": "save", "version": 1}).status_code, 409)
        self.assertNotContains(self.client.get(self.url), "Record submission")
