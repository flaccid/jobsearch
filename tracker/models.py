from base64 import b64encode
from uuid import uuid4

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone


class GoogleIdentity(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    subject = models.CharField(max_length=255, unique=True)
    avatar = models.BinaryField(blank=True, default=bytes)

    @property
    def avatar_url(self):
        if self.avatar:
            return "data:image/jpeg;base64," + b64encode(self.avatar).decode("ascii")
        return ""


class SiteBranding(models.Model):
    name = models.CharField("Site name", max_length=100)


class SearchReview(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    started = models.DateField()
    dismissed = models.DateTimeField(auto_now=True)


class EmployerBoard(models.Model):
    slug = models.CharField("Greenhouse board ID", max_length=100, unique=True,
                            validators=[RegexValidator(r"^[a-z0-9-]+\Z", "Use a lowercase board ID.")])
    company = models.CharField(max_length=200)
    status = models.CharField(max_length=16, default="suggested",
                              choices=[("suggested", "Suggested"), ("active", "Monitoring"), ("paused", "Paused")])
    location = models.CharField(max_length=100, default="Australia", blank=True,
                                help_text="Location text to match; blank imports all locations.")
    reason = models.TextField(blank=True)
    evidence = models.ForeignKey("Opportunity", blank=True, null=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = "employer watchlist entry"
        verbose_name_plural = "employer watchlist"

    def __str__(self):
        return self.company


APPLICATION_STAGES = [
    ("preparing", "Preparing Application"), ("applied", "Applied"),
    ("screening", "Screening"), ("interviewing", "Interviewing"),
]
CLOSE_REASONS = {
    "closed": {"not_suitable": "Not Suitable", "not_interested": "Not Interested",
               "low_remuneration": "Low Remuneration", "role_filled": "Role Filled", "other": "Other"},
    "closed_won": {"job_offer": "Job Offer"},
    "closed_lost": {"employer_declined": "Declined by Employer", "offer_declined": "Offer Declined by Me",
                    "withdrawn": "Application Withdrawn", "role_filled": "Role Filled", "other": "Other"},
}


class OpportunityQuerySet(models.QuerySet):
    def with_availability(self):
        sources = Listing.objects.filter(job_id=models.OuterRef("pk"))
        # Missing from a search is not an expiry signal. Another source without
        # a deadline may still have a valid posting for the same opportunity.
        remaining = sources.exclude(expires_at__lte=timezone.now())
        return self.annotate(expired=models.Exists(sources) & ~models.Exists(remaining))

    def with_source_link(self):
        # The display URL can change when another listing is linked to this job.
        latest = Revision.objects.filter(
            listing__job_id=models.OuterRef("pk"), listing__board="feed:himalayas",
            snapshot__url__startswith="https://",
        ).exclude(listing__expires_at__lte=timezone.now()).order_by("-pk").values("snapshot__url")[:1]
        return self.with_availability().annotate(himalayas_url=models.Subquery(latest, output_field=models.TextField()))


class Opportunity(models.Model):
    objects = OpportunityQuerySet.as_manager()
    company = models.CharField(max_length=200)
    title = models.CharField(max_length=300)
    url = models.URLField(blank=True, max_length=2000)
    location = models.CharField(max_length=500, blank=True)
    description = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)
    stage = models.CharField(max_length=20, default="inbox", choices=[
        ("inbox", "Inbox"), ("tenure_check", "Check if permanent"), ("remote_check", "Remote considered"),
        ("earmarked", "Earmarked"), *APPLICATION_STAGES,
        ("closed", "Closed"), ("closed_won", "Closed Won"), ("closed_lost", "Closed Lost")])
    close_reason = models.CharField(max_length=24, blank=True,
                                   choices={k: v for group in CLOSE_REASONS.values() for k, v in group.items()})
    close_note = models.TextField(blank=True, help_text="Optional context for the close reason.")
    notes = models.TextField(blank=True)
    follow_up = models.DateField(blank=True, null=True)
    priority = models.PositiveSmallIntegerField(default=3, help_text="1 = highest priority")
    eligibility = models.CharField(max_length=20, default="unknown", choices=[
        ("unknown", "Needs review"), ("remote_au", "Confirmed AU remote"),
        ("ineligible", "Ineligible")])

    class Meta:
        verbose_name_plural = "opportunities"
        constraints = [models.CheckConstraint(
            condition=models.Q(stage="closed", close_reason__in=list(CLOSE_REASONS["closed"])) |
                      models.Q(stage="closed_won", close_reason__in=list(CLOSE_REASONS["closed_won"])) |
                      models.Q(stage="closed_lost", close_reason__in=list(CLOSE_REASONS["closed_lost"])) |
                      (~models.Q(stage__in=list(CLOSE_REASONS)) & models.Q(close_reason="", close_note="")),
            name="opportunity_closure_matches_stage",
        )]

    def __str__(self):
        return f"{self.company} — {self.title}"


class Listing(models.Model):
    job = models.ForeignKey(Opportunity, related_name="listings", on_delete=models.PROTECT)
    board = models.CharField(max_length=100)
    external_id = models.CharField(max_length=100)
    last_seen = models.DateTimeField()
    expires_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["board", "external_id"], name="unique_board_job")]

    @staticmethod
    def label_for_board(board):
        method, _, site = board.partition(":")
        provider = {"linkedin": "LinkedIn", "seek": "SEEK"}.get(site, site)
        if method == "jobspy":
            return f"{provider} (JobSpy search)"
        if method == "qualify":
            return f"{provider} (qualified posting)"
        if method == "alert":
            return f"{provider} (email alert)"
        if method == "feed":
            return {"adzuna": "Adzuna AU", "himalayas": "Himalayas", "lever": "Lever employer listings",
                    "ashby": "Ashby employer listings", "greenhouse": "Greenhouse employer discovery"}.get(site, site)
        employer = {"gitlab": "GitLab", "elastic": "Elastic"}.get(board, board)
        return f"{employer} (Greenhouse employer board)"

    @property
    def source_label(self):
        return self.label_for_board(self.board)

    @property
    def feed_url(self):
        if ":" not in self.board:
            return f"https://boards-api.greenhouse.io/v1/boards/{self.board}/jobs?content=true"
        return ""

    def __str__(self):
        source = self.board if ":" in self.board else f"Greenhouse: {self.board}"
        return f"{source}/{self.external_id}"


class Revision(models.Model):
    listing = models.ForeignKey(Listing, related_name="revisions", on_delete=models.CASCADE)
    captured = models.DateTimeField(auto_now_add=True)
    snapshot = models.JSONField()

    def __str__(self):
        return f"{self.listing} at {self.captured:%Y-%m-%d %H:%M}"


class CareerRelease(models.Model):
    """Append-only: applications retain the exact PDFs and facts used at preparation."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)
    source_commit = models.CharField(max_length=40)
    full_name = models.CharField(max_length=150)
    examples = models.TextField()
    resume = models.BinaryField()
    cv = models.BinaryField()
    checksums = models.JSONField()
    evidence = models.JSONField(default=list, blank=True)
    approved = models.BooleanField(default=True)


class WritingPreferences(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    identity = models.TextField(max_length=800, blank=True)
    style = models.TextField(max_length=600, blank=True)
    preferred_model = models.CharField(max_length=40, blank=True)


class ContactProfile(models.Model):
    """Confirmed private answers for review and optional browser prefill."""
    LEVELS = [(level, level) for level in ("Beginner", "Intermediate", "Advanced", "Expert")]
    salary_policy = models.CharField("salary approach", max_length=20, blank=True, choices=[
        ("employer_first", "Ask for the employer’s range or first offer"),
        ("discuss", "Discuss salary at interview"),
    ])
    availability = models.CharField(max_length=12, blank=True, choices=[
        ("now", "Immediately"), ("1w", "1 week"), ("2w", "2 weeks"), ("4w", "4 weeks"),
    ])
    go_level = models.CharField("Go", max_length=16, choices=LEVELS, blank=True)
    python_level = models.CharField("Python", max_length=16, choices=LEVELS, blank=True)
    javascript_level = models.CharField("JavaScript", max_length=16, choices=LEVELS, blank=True)

    def application_defaults(self):
        return [(label, value) for label, value in (
            ("Salary", self.get_salary_policy_display()), ("Availability", self.get_availability_display()),
            ("Go", self.go_level), ("Python", self.python_level), ("JavaScript", self.javascript_level),
        ) if value]

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    full_name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    linkedin = models.URLField(blank=True)
    portfolio = models.URLField(blank=True)
    first_name = models.CharField(max_length=100, blank=True)
    last_name = models.CharField(max_length=100, blank=True)
    preferred_name = models.CharField(max_length=100, blank=True)
    screening = models.TextField(blank=True, max_length=6000)
    interview_format = models.CharField("preferred interview format", max_length=10, blank=True,
                                        choices=[("Video", "Video"), ("Phone", "Phone")])
    confirmed = models.DateTimeField(auto_now=True)


class Application(models.Model):
    STATUS = [("submitted", "Submitted"), ("active", "Active"), ("inactive", "Inactive"),
              ("in_process", "In process"), ("not_shared", "Not sharing updates"),
              ("resume_screening", "Resume screening"), ("review", "In review"), ("interview", "Interview"),
              ("offer", "Offer"), ("rejected", "Not selected"), ("withdrawn", "Withdrawn")]
    portal_status = models.CharField(max_length=20, choices=STATUS, blank=True)
    greenhouse_id = models.CharField(max_length=20, blank=True)
    portal_checked = models.DateTimeField(null=True)
    job = models.OneToOneField(Opportunity, on_delete=models.PROTECT)
    release = models.ForeignKey(CareerRelease, on_delete=models.PROTECT)
    snapshot = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)
    destination = models.URLField(max_length=2000)
    document = models.CharField(max_length=6, choices=[("resume", "Résumé"), ("cv", "CV")], default="resume")
    letter = models.TextField(blank=True)
    answers = models.TextField(blank=True)
    questions = models.JSONField(default=list, blank=True)
    submitted = models.DateTimeField(null=True)
    uncertain_since = models.DateTimeField(null=True)
    cancelled = models.DateTimeField(null=True)
    receipt = models.TextField(blank=True)
    email_events = models.JSONField(default=list, blank=True)
    tailored = models.ForeignKey("ResumeVariant", null=True, on_delete=models.PROTECT, related_name="+")

    @property
    def selected_pdf(self):
        if self.document == "resume" and self.tailored_id:
            return self.tailored.content
        return getattr(self.release, self.document)

    def checksum(self, document):
        if document == "resume" and self.tailored_id:
            return self.tailored.sha256
        return self.release.checksums[document]


class ResumeVariant(models.Model):
    application = models.ForeignKey(Application, related_name="variants", on_delete=models.CASCADE)
    version = models.PositiveIntegerField()
    content = models.BinaryField()
    sha256 = models.CharField(max_length=64)
    approved = models.DateTimeField(null=True)


class HandoffIssue(models.Model):
    KINDS = [("manual", "Manual intervention"), ("failure", "Form or upload failed")]
    application = models.ForeignKey(Application, related_name="handoff_issues", on_delete=models.CASCADE)
    version = models.PositiveIntegerField()
    host = models.CharField(max_length=253)
    kind = models.CharField(max_length=12, choices=KINDS)
    recorded = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["application", "version", "kind"], name="unique_handoff_issue")]
        ordering = ["-recorded"]


class SubmittedFile(models.Model):
    application = models.ForeignKey(Application, related_name="submitted_files", on_delete=models.PROTECT)
    filename = models.CharField(max_length=255)
    content = models.BinaryField()
    sha256 = models.CharField(max_length=64)
    archived = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["application", "sha256"], name="unique_submission_file")]


class PacketVersion(models.Model):
    application = models.ForeignKey(Application, related_name="history", on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    archived = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=60)
    packet = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["application", "version"], name="unique_packet_version")]
        ordering = ["-version"]


class SavedAnswer(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    source = models.ForeignKey(Application, on_delete=models.PROTECT)
    source_version = models.PositiveIntegerField()
    question = models.CharField(max_length=220)
    answer = models.TextField()
    confirmed = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "question"], name="unique_reviewed_answer")]


class AdScreenshot(models.Model):
    application = models.OneToOneField(Application, on_delete=models.CASCADE, related_name="ad_screenshot")
    source = models.URLField(max_length=2000)
    captured = models.DateTimeField(auto_now_add=True)
    backfilled = models.BooleanField()
    sha256 = models.CharField(max_length=64)
    png = models.BinaryField()


class DiscoveryBatch(models.Model):
    """One private, replaceable review per operator; never store raw HTML or credentials."""
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    token = models.UUIDField(default=uuid4)
    created = models.DateTimeField(auto_now=True)
    payload = models.JSONField()


class ImportRun(models.Model):
    board = models.CharField(max_length=100)
    started = models.DateTimeField(auto_now_add=True)
    finished = models.DateTimeField(null=True)
    counts = models.JSONField(default=dict)
    outcomes = models.JSONField(default=dict, blank=True, help_text="LinkedIn posting ID → outcome for this search.")
    error = models.TextField(blank=True)

    @classmethod
    def source_checks(cls):
        sources = []
        if settings.LIVE_FEEDS:
            sources.extend(["feed:lever", "feed:himalayas", "feed:adzuna", "feed:greenhouse"])
            if settings.ASHBY_BOARDS:
                sources.append("feed:ashby")
            sources.extend(EmployerBoard.objects.filter(status="active").order_by("company").values_list("slug", flat=True))
        sources.extend(f"jobspy:{site}" for site in settings.JOBSPY_SITES)
        ids = cls.objects.filter(board__in=sources).values("board").annotate(last=models.Max("pk")).values("last")
        latest = {run.board: run for run in cls.objects.filter(pk__in=ids).only("board", "finished", "error")}
        return {source: latest.get(source) for source in sources}
