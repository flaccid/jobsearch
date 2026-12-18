"""Compare vacancies without following redirects or merging review history."""
import re
from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import Q

from .alerts import job_link
from .descriptions import readable_text
from .job_search import (ENGINEERING_DUTIES, FULLY_REMOTE, INFRA_WORK, PERMANENT, REMOTE_BADGE,
                         role_employment_text, role_issue, work_checks)
from .models import Application, CareerRelease, HandoffIssue, Opportunity
from .remuneration import END_OF_AD, advertised_amounts


def match_summary(job, tags=()):
    """Explain the saved ad without changing the reviewer's decisions."""
    text = END_OF_AD.split(readable_text(job.description), maxsplit=1)[0]
    duties = role_employment_text(text, job.company)
    row = dict(title=job.title, company=job.company, location=job.location)
    (employment, term), (remote, arrangement), client = work_checks("saved", row, text)
    evidence, checks, preferences = [], [], []
    if job.location:
        evidence.append(("Listed location", job.location))
    for label, reason in (("Remote work", arrangement), ("Employment", term)):
        if reason:
            checks.append((label, reason))
    issue = role_issue(job.title, text, re.compile(settings.JOB_TITLE_PATTERN), job.company)
    if client:
        preferences.append(("Client work", f"“{client}” conflicts with your role preferences."))
    if issue:
        preferences.append(issue)
    else:
        preferences.append(("Role", job.title))
    infrastructure = INFRA_WORK.search(duties)
    engineering = infrastructure or ENGINEERING_DUTIES.search(duties)
    for label, pattern, source in (
        ("Engineering duties", INFRA_WORK if infrastructure else ENGINEERING_DUTIES, duties),
        ("Remote work", FULLY_REMOTE, "" if remote else REMOTE_BADGE.sub("", job.title + "\n" + duties)),
        ("Employment", PERMANENT, "" if employment else duties),
    ):
        match = pattern.search(source)
        if match:
            excerpt = source[max(0, match.start()-45):match.end()+55]
            target = preferences if label == "Engineering duties" else evidence
            target.append((label, "“" + " ".join(excerpt.split()) + "”"))
    role_text = f"{job.title}\n{duties}"
    hits = [tag for tag, pattern in tags if pattern.search(role_text)]
    return {"evidence": evidence, "checks": checks, "preferences": preferences,
            "excluded": bool(issue or client or employment == "filtered_employment" or remote == "filtered_remote"),
            "duty": engineering.group() if engineering else "", "infrastructure": bool(infrastructure),
            "tags": hits, "pay": next(advertised_amounts(job.title, text), None)}


def career_tags(user):
    release = CareerRelease.objects.filter(owner=user, approved=True).only("examples", "evidence").order_by("-pk").first()
    if not release:
        return []
    if release.evidence:
        tags = [tag for fact in release.evidence for tag in fact["tags"]]
    else:
        tags = [tag for line in release.examples.splitlines() for tag in line.partition("|")[0].split(",")]
    unique = {tag.strip().casefold(): tag.strip() for tag in tags if tag.strip()}
    return [(tag, re.compile(r"(?<!\w)" + re.escape(tag) + r"(?!\w)", re.I))
            for key, tag in sorted(unique.items())
            if key not in {"platform", "engineering", "cloud", "infrastructure", "delivery", "leadership", "support"}]


def ranked_matches(jobs, user):
    tags = career_tags(user)
    results = []
    for job in jobs:
        summary = match_summary(job, tags)
        if summary["excluded"]:
            continue
        seen = job.latest_seen or job.created
        rank = (job.priority, len(summary["checks"]), not summary["infrastructure"], not summary["duty"],
                -min(len(summary["tags"]), 5), not summary["pay"], -seen.timestamp(), -job.pk)
        results.append({"job": job, "rank": rank, "seen": seen, **summary})
    return sorted(results, key=lambda row: row["rank"])


PORTALS = {
    "boards.greenhouse.io": ("Greenhouse", r"/([\w-]+)/jobs/(\d+)/?"),
    "job-boards.greenhouse.io": ("Greenhouse", r"/([\w-]+)/jobs/(\d+)/?"),
    "job-boards.eu.greenhouse.io": ("Greenhouse EU", r"/([\w-]+)/jobs/(\d+)/?"),
    "jobs.lever.co": ("Lever", r"/([\w-]+)/([\w-]+)(?:/apply)?/?"),
    "jobs.ashbyhq.com": ("Ashby", r"/([\w-]+)/([a-fA-F0-9-]{36})(?:/application)?/?"),
    "ats.rippling.com": ("Rippling", r"/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)/jobs/([a-f0-9-]{36})(?:/apply)?/?"),
}
REQUISITION = re.compile(
    r"\b(?:job\s+)?req(?:uisition)?(?:\s+(?:id|number|no\.?))?\s*[:#]\s*([a-z0-9][a-z0-9_-]*)", re.I)


def posting(url):
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443):
            return None
    except ValueError:
        return None
    board = job_link(url)
    if board:
        return board[0], "", board[1]
    if parts.hostname in PORTALS:
        portal, pattern = PORTALS[parts.hostname]
        match = re.fullmatch(pattern, parts.path)
        if match:
            return portal, *match.groups()


def requisition(text):
    ids = {value.upper() for value in REQUISITION.findall(text) if re.search(r"\d", value)}
    return ids.pop() if len(ids) == 1 else None


def destination_host(url):
    try:
        return (urlsplit(url).hostname or "").rstrip(".").lower() or "Unknown"
    except ValueError:
        return "Unknown"


def destination_outcomes(user):
    """Count distinct private packets per host and outcome, even across revisions."""
    owned = Application.objects.filter(release__owner=user)
    hosts = {}

    def add(host, kind, pk):
        row = hosts.setdefault(host, {"manual": set(), "failure": set(), "confirmed": set()})
        row[kind].add(pk)

    for pk, url in owned.filter(submitted__isnull=False).values_list("pk", "destination"):
        add(destination_host(url), "confirmed", pk)
    for host, kind, pk in HandoffIssue.objects.filter(application__in=owned).values_list("host", "kind", "application_id"):
        add(host, kind, pk)
    return [{"host": host, **{kind: len(ids) for kind, ids in counts.items()}}
            for host, counts in sorted(hosts.items())]


def destination_conflict(original, destination):
    source, target = posting(original), posting(destination)
    return bool(source and target and source[0] == target[0] and source != target)


def prefill_portal(url):
    """Match the direct form routes accepted by apply_extension/adapter.js."""
    identity = posting(url)
    if not identity:
        return None
    portal, employer, token = identity
    parts = urlsplit(url)
    if portal in {"Greenhouse", "Greenhouse EU"}:
        return portal
    if portal == "Lever" and parts.path.rstrip("/") == f"/{employer}/{token}/apply":
        return portal
    if (portal == "Rippling" and parts.path.endswith("/apply") and not parts.fragment
            and parts.query == f"jobBoardSlug={employer}&jobId={token}&step=application"):
        return portal


def related_jobs(job, user):
    """Private destination matches must only use the viewer's own packets."""
    owned = Application.objects.filter(release__owner=user)
    destination = owned.filter(job=job).values_list("destination", flat=True).first()
    keys = {posting(job.url), posting(destination or "")} - {None}
    company = job.company.strip()
    req = requisition(job.description)
    candidates = Q(pk__in=[])
    if company:
        employer = Q(company__iexact=company)
        candidates |= employer if req else employer & Q(title__iexact=job.title)
    for _, _, token in keys:
        candidates |= Q(url__contains=token) | Q(pk__in=owned.filter(destination__contains=token).values("job_id"))
    jobs = Opportunity.objects.filter(candidates).exclude(pk=job.pk).order_by("-pk")
    destinations = dict(owned.filter(job__in=jobs).values_list("job_id", "destination"))
    matches = []
    if not req:
        jobs = jobs.defer("description")
    for other in jobs:
        other_keys = {posting(other.url), posting(destinations.get(other.pk, ""))} - {None}
        if keys & other_keys:
            reason = "Same posting URL"
        elif company and company.casefold() == other.company.casefold():
            other_req = req and requisition(other.description)
            if req and other_req:
                if req != other_req:
                    continue
                reason = f"Same employer and requisition {req}"
            elif job.title.strip().casefold() == other.title.strip().casefold():
                if any(a[0] == b[0] and a != b for a in keys for b in other_keys):
                    continue
                reason = "Same employer and title only"
            else:
                continue
        else:
            continue
        matches.append((other, reason))
    return matches
