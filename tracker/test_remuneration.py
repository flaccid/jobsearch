from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .ingestion import ingest
from .remuneration import remuneration


class RemunerationTests(SimpleTestCase):
    def test_advertised_amounts_keep_currency_period_and_super(self):
        for ad, expected in [
            ("Salary package: $80K-$100K Base + Super (DOE)", "$80K-$100K Base + Super"),
            ("<p>Pay: <strong>A$135,000 – A$202,600</strong></p>", "A$135,000 – A$202,600"),
            ("Up to $780/day incl. Super", "Up to $780/day incl. Super"),
            ("Rate: $95.50 per hour", "$95.50 per hour"),
            ("250K AUD/yr - 400K AUD/yr\nRemote", "250K AUD/yr - 400K AUD/yr"),
            ("Salary range: 214,000 - 242,000 AUD + Super", "214,000 - 242,000 AUD + Super"),
            ("Compensation: USD$134,450.00 - USD $167,258.30.", "USD$134,450.00 - USD $167,258.30"),
            ("Salary: $150k plus super and a training allowance", "$150k plus super"),
        ]:
            with self.subTest(ad=ad):
                self.assertEqual(remuneration("", ad), expected)
        self.assertEqual(remuneration("Platform Engineer | $180K", ""), "$180K")

    def test_ignore_non_pay_and_other_vacancies(self):
        for text in [
            "Up to $2,000 per year for training and certifications",
            "We match up to $2000 for donations", "$3,000 employee referral payment",
            "Salary packaging of $15,900", "Competitive salary with 12% super",
            "Salary review after 6 months", "Raised $500 million in funding",
            "Remote\nSet alert for similar jobs\nOther Engineer\n170K AUD/yr - 200K AUD/yr",
            "About the job\nMore jobs\nOther company\nSalary: $180,000",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(remuneration("", text))


class RemunerationColumnTests(TestCase):
    def test_table_reflects_new_and_revised_ads(self):
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        url = reverse("admin:tracker_opportunity_changelist")
        fields = dict(title="Engineer", company="Example", url="https://example.org/job/1")
        ingest("example", "1", dict(fields, description="Salary: $160k + super"))
        page = self.client.get(url)
        self.assertContains(page, 'class="field-rem">$160k + super')
        ingest("example", "1", dict(fields, description="Negotiable"))
        page = self.client.get(url)
        self.assertNotContains(page, "$160k")
        self.assertContains(page, 'class="field-rem">—')
