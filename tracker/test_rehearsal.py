import hashlib
import io
import json
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .drafting import draft_letter, letter_evidence, question_evidence
from .letter_pdf import letter_pdf
from .models import Application, CareerRelease, Opportunity
from .rehearsal import SAMPLE


def bundle(tamper=False, extra=None):
    source = b"""# Test Applicant

## Open Source & Independent Engineering
### Example project
- Built a Kubernetes controller.

## Experience
### Engineer at Example
Jan 2020 - Dec 2024
- Built AWS environments using Terraform.

## Courses
- Private course
"""
    files = {"cv.md": source, "resume.md": source, "cv.pdf": letter_pdf("Full CV"),
             "resume.pdf": letter_pdf("Short resume"), **(extra or {})}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    if tamper:
        files["resume.pdf"] = files["cv.pdf"]
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("manifest.json", json.dumps({"commit": "a" * 40, "sha256": hashes}))
    return SimpleUploadedFile("materials.zip", buf.getvalue())


class RehearsalTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("test-applicant")
        self.client.force_login(self.user)
        self.materials = reverse("materials")
        self.practice = reverse("rehearsal")
        self.suggest = reverse("practice_suggest")

    @override_settings(DRAFT_MODEL="example", DRAFT_ENDPOINT="https://example.invalid/v1/chat/completions")
    @patch("tracker.drafting.requests.post")
    def test_writing_preferences_and_local_letter_format(self, post):
        url = reverse("writing_preferences")
        self.assertRedirects(self.client.post(url, {"identity": "Developer enablement", "style": "Use short sentences."}), url)
        release = CareerRelease.objects.create(owner=self.user, full_name="Private Applicant",
                                              examples=SAMPLE.examples, resume=b"", cv=b"", checksums={})
        action = f"{self.suggest}?release={release.pk}"
        data = {"kind": "letter", "preview": "yes", "limit": "1000"}
        sample = self.client.post(self.suggest, data).json()["prompt"]
        self.assertNotIn("Developer enablement", sample)
        self.assertNotIn("Use short sentences.", sample)
        preview = self.client.post(action, data).json()["prompt"]
        self.assertIn("Developer enablement", preview)
        self.assertIn("Use short sentences.", preview)
        self.assertNotIn("Private Applicant", preview)
        answer = self.client.post(action, {**data, "kind": "answer", "question": "Describe your AWS work."})
        self.assertNotIn("Developer enablement", answer.json()["prompt"])
        self.assertIn("Use short sentences.", answer.json()["prompt"])
        post.assert_not_called()
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"choices": [{"message": {
            "content": "Dear Hiring Manager,\n\nI used Terraform.\n\nKind regards,\n[Name]"}}]}
        result = self.client.post(action, {"kind": "letter", "model": "yes", "limit": "60"}).json()
        self.assertTrue(result["over"])
        self.assertEqual(result["text"], "Dear Hiring Team,\n\nI used Terraform.\n\nKind regards,\nPrivate Applicant")
        payload = post.call_args.kwargs["json"]["messages"]
        self.assertNotIn("Private Applicant", str(payload))
        self.assertIn("Developer enablement", payload[1]["content"])
        short = self.client.post(action, {"kind": "short", "model": "yes"}).json()
        self.assertEqual(short["text"], "I used Terraform.")
        self.client.force_login(get_user_model().objects.create_superuser("different"))
        self.assertNotContains(self.client.get(url), "Developer enablement")

    def test_letter_coverage_and_cap(self):
        facts = [{"tags": ["AWS"], "sentence": f"Example {i}."} for i in range(9)]
        facts.append({"tags": ["Terraform"], "sentence": "I managed infrastructure as code."})
        release = CareerRelease(evidence=facts)
        matches = letter_evidence({"title": "AWS", "description": "Terraform"}, release)
        self.assertEqual(len(matches), 6)
        self.assertEqual(matches[1]["sentence"], "I managed infrastructure as code.")

    def test_distinct_sources_at_same_line_need_separate_approval(self):
        extra = {"projects.md": b"# Portfolio\n## Projects\n### Controller\n- Built with Go.\n",
                 "resume.md": b"# Test Applicant\n## Professional Experience\n### Company\n- Managed AWS.\n"}
        response = self.client.post(self.materials, {"bundle": bundle(extra=extra)})
        page = self.client.get(response.url)
        self.assertContains(page, "Résumé line 4")
        self.assertContains(page, "Projects line 4")
        self.assertRedirects(self.client.post(response.url, {
            "action": "approve", "include": "Résumé-4", "text-Résumé-4": "I managed AWS.",
        }), self.materials)
        release = CareerRelease.objects.get()
        self.assertEqual([fact["document"] for fact in release.evidence], ["Résumé"])
        self.assertEqual(release.examples, "AWS | I managed AWS.")

    def test_review_and_activate(self):
        self.assertNotContains(self.client.get(self.materials), "This field is required.")
        self.assertContains(self.client.post(self.materials, {}), "This field is required.")
        self.assertContains(self.client.post(self.materials, {"bundle": bundle(True)}), "Invalid release")
        self.assertFalse(CareerRelease.objects.exists())
        response = self.client.post(self.materials, {"bundle": bundle()})
        release = CareerRelease.objects.get()
        self.assertFalse(release.approved)
        self.assertEqual([f["kind"] for f in release.evidence], ["project", "employment"])
        self.assertContains(self.client.get(response.url), "Engineer at Example")
        practice = f"{self.practice}?release={release.pk}"
        self.assertEqual(self.client.get(practice).status_code, 404)
        line = release.evidence[1]["line"]
        self.assertRedirects(self.client.post(response.url, {
            "action": "approve", "include": str(line), f"text-{line}": "I provisioned AWS with Terraform.",
        }), self.materials)
        release.refresh_from_db()
        self.assertTrue(release.approved)
        self.assertEqual(len(release.evidence), 1)
        self.assertContains(self.client.get(practice), "I provisioned AWS with Terraform.")
        self.assertNotContains(self.client.get(practice), "Built a Kubernetes controller")
        self.assertEqual(self.client.post(response.url, {"action": "discard"}).status_code, 409)
        self.client.force_login(get_user_model().objects.create_superuser("someone-else"))
        self.assertEqual(self.client.get(practice).status_code, 404)
        self.assertEqual(self.client.get(reverse("preview_document", args=[release.pk, "cv"])).status_code, 404)

    @patch("tracker.drafting.requests.post")
    def test_fictional_practice_and_manual_questions(self, post):
        self.assertContains(self.client.get(self.practice), "Example Systems")
        data = {"kind": "answer", "question": "Describe your AWS experience.", "limit": "5"}
        answer = self.client.post(self.suggest, data).json()
        self.assertTrue(answer["over"])
        self.assertIn("Terraform", answer["text"])
        for question in ("Describe your AWS salary expectations", "How many years of AWS experience?",
                         "Tell us about your work rights for AWS", "Do you consent?", "Describe your Rust work."):
            result = self.client.post(self.suggest, {**data, "model": "yes", "question": question}).json()
            self.assertNotIn("text", result)
        post.assert_not_called()
        self.assertFalse(Application.objects.exists())
        self.assertFalse(Opportunity.objects.exists())
        self.assertFalse(CareerRelease.objects.exists())

    @override_settings(DRAFT_MODEL="example", DRAFT_ENDPOINT="https://example.invalid/v1/chat/completions")
    @patch("tracker.drafting.requests.post")
    def test_inference_is_opt_in_and_scoped(self, post):
        data = {"kind": "answer", "question": "Describe your Terraform experience."}
        self.client.post(self.suggest, data)
        post.assert_not_called()
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"choices": [{"message": {"content": "I used Terraform."}}]}
        response = self.client.post(self.suggest, {**data, "model": "yes"})
        self.assertEqual(response.json()["text"], "I used Terraform.")
        payload = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
        self.assertEqual(len(payload["approved_examples"]), 1)
        self.assertNotIn("Alex Example", str(payload))
        post.return_value.json.return_value = {"choices": [{"message": {"content": "I saved 75%."}}]}
        self.assertEqual(self.client.post(self.suggest, {**data, "model": "yes"}).status_code, 422)
        self.assertFalse(Application.objects.exists())

    @override_settings(DRAFT_CLAUDE="/local/claude", DRAFT_ENDPOINT="")
    @patch("tracker.drafting.subprocess.run")
    def test_cli_and_prompt_exclude_contact_bank(self, run):
        contacts = reverse("contacts")
        self.client.post(contacts, {"email": "private@example.org"})
        self.assertNotContains(self.client.get(contacts), "private@example.org")
        self.assertRedirects(self.client.post(contacts, {"email": "private@example.org", "confirm": "on"}), contacts)
        self.assertContains(self.client.get(contacts), "private@example.org")
        data = {"kind": "answer", "question": "Describe your AWS experience.", "model": "yes"}
        preview = self.client.post(self.suggest, {**data, "preview": "yes"}).json()["prompt"]
        self.assertIn("Terraform", preview)
        self.assertNotIn("private@example.org", preview)
        self.client.post(self.suggest, {**data, "question": "Describe your AWS salary."})
        run.assert_not_called()
        run.return_value.stdout = "I used Terraform on AWS."
        self.assertEqual(self.client.post(self.suggest, data).json()["text"], run.return_value.stdout)
        self.assertNotIn("private@example.org", run.call_args.kwargs["input"])
        self.assertNotIn(data["question"], str(run.call_args.args))
        run.side_effect = OSError("private diagnostic")
        self.assertNotContains(self.client.post(self.suggest, data), "private diagnostic", status_code=422)
        self.client.force_login(get_user_model().objects.create_superuser("other"))
        self.assertNotContains(self.client.get(contacts), "private@example.org")

    def test_letter_instructions_and_no_unsupported_inference(self):
        ad = {"title": "AWS Engineer", "company": "Example", "description": "Please submit a CV only."}
        self.assertEqual(draft_letter(ad, SAMPLE), "")
        self.assertFalse(question_evidence("Describe your eligibility for AWS work", SAMPLE))

    @override_settings(DRAFT_BRIDGE_KEY="test-secret", DRAFT_MODEL="claude-sonnet")
    @patch("tracker.drafting.requests.Session.request")
    def test_subscription_is_owner_only_and_per_request(self, request):
        data = {"kind": "answer", "question": "Describe your Terraform experience.",
                "draft_model": "claude-sonnet"}
        models = reverse("drafting_models")
        with self.settings(DRAFT_BRIDGE_OWNER=str(self.user.pk)):
            self.assertContains(self.client.get(self.practice), models)
            self.client.post(self.suggest, data)
            self.client.post(self.suggest, {**data, "preview": "yes", "model": "yes"})
            data["model"] = "yes"
            for changed in ({"draft_model": "unapproved"}, {"question": "Describe your Terraform salary."}):
                self.assertNotIn("text", self.client.post(self.suggest, {**data, **changed}).json())
            request.assert_not_called()
            request.return_value.status_code = 200
            request.return_value.json.return_value = {"models": ["claude-sonnet", "unapproved"]}
            self.assertEqual(self.client.get(models).json()["models"], {"claude-sonnet": "Claude Pro · Sonnet"})
            self.client.post(reverse("writing_preferences"), {"preferred_model": "chatgpt-codex"})
            self.assertEqual(self.client.get(models).json()["default"], "claude-sonnet")
            request.return_value.json.return_value = {"models": ["claude-sonnet", "chatgpt-codex"]}
            self.assertEqual(self.client.get(models).json()["default"], "chatgpt-codex")
            request.return_value.json.return_value = {"text": "I used Terraform on AWS."}
            for model in ("claude-sonnet", "claude-haiku", "claude-opus", "chatgpt-codex"):
                request.reset_mock()
                self.assertIn("text", self.client.post(self.suggest, {**data, "draft_model": model}).json())
                self.client.post(self.suggest, {**data, "draft_model": model, "model": ""})
                request.assert_called_once()
                payload = request.call_args.kwargs["json"]
                self.assertEqual(payload["model"], model)
                self.assertEqual(len(payload["context"]["approved_examples"]), 1)
                self.assertNotIn("test-secret", str(payload))
            request.return_value.status_code = 409
            self.assertEqual(self.client.post(self.suggest, data).status_code, 422)
            request.reset_mock()
            self.client.force_login(get_user_model().objects.create_superuser("not-owner"))
            self.assertEqual(self.client.get(models).status_code, 403)
            self.assertEqual(self.client.post(self.suggest, data).status_code, 422)
            request.assert_not_called()
