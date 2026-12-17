"""Extract a single public posting and evaluate it against the workbench rules."""
import json
import re
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from django.conf import settings
from django.utils import timezone

from .alerts import job_link
from .descriptions import readable_text
from .eligibility import AU, AU_HIRING, REGIONAL
from .job_search import LOOKBACK_DAYS, role_issue, work_checks
from .remuneration import hourly_pay


RESULTS = {
    "inbox": "Matches: Australian location, relevant engineering work, remote work and permanent employment.",
    "tenure_check": "Eligible to import into Check if permanent. Permanent employment can be confirmed after import.",
    "remote_check": "Eligible to import into Remote considered. Check hiring location, remote terms and hours.",
    "rejected": "Not eligible for import under your current criteria.",
}
IMPORTABLE = {"inbox", "remote_check", "tenure_check"}


def job_nodes(value):
    if isinstance(value, list):
        for child in value:
            yield from job_nodes(child)
    if isinstance(value, dict):
        if value.get("@type") == "JobPosting":
            yield value
        elif "@graph" in value:
            yield from job_nodes(value["@graph"])


def locations(value):
    if isinstance(value, list):
        return "; ".join(filter(None, map(locations, value)))
    if isinstance(value, dict):
        if "address" in value:
            return locations(value["address"])
        return ", ".join(filter(None, (locations(value.get(k)) for k in
                                      ("name", "addressLocality", "addressRegion", "addressCountry"))))
    if isinstance(value, str):
        return "Australia" if value.upper() == "AU" else value
    return ""


def extract(html, provider):
    page = BeautifulSoup(html, "html.parser")
    def text(selector):
        tag = page.select_one(selector)
        return tag.get_text(" ", strip=True) if tag else ""

    job = {}
    for script in page.select('script[type="application/ld+json"]'):
        try:
            job = next(job_nodes(json.loads(script.get_text())), {})
        except (TypeError, ValueError):
            continue
        if job:
            break
    organisation = job.get("hiringOrganization") or {}
    title = job.get("title") or text("h1")
    company = organisation.get("name", "") if isinstance(organisation, dict) else ""
    description = job.get("description") or ""
    place = locations(job.get("applicantLocationRequirements")) or locations(job.get("jobLocation"))
    tenure = job.get("employmentType") or ""
    remote = job.get("jobLocationType") == "TELECOMMUTE"
    if provider == "linkedin":
        company = company or text(".topcard__org-name-link")
        place = place or text(".topcard__flavor--bullet")
        if not description:
            description = str(page.select_one(".show-more-less-html__markup") or "")
        for field in page.select(".description__job-criteria-item"):
            label = field.select_one("h3")
            value = field.select_one(".description__job-criteria-text")
            if label and value and label.get_text(strip=True).casefold() == "employment type":
                if not tenure:
                    tenure = value.get_text(strip=True)
        header = page.select_one(".top-card-layout, .job-details-jobs-unified-top-card__container--two-pane")
        if header:
            rate = hourly_pay(header.get_text(" ", strip=True))
            if rate:
                description = f"{rate}\n" + description
            labels = {s.strip().casefold() for s in header.stripped_strings}
            if not tenure:
                tenure = ", ".join(sorted(labels & {"full-time", "full time", "contract", "temporary", "part-time"}))
            if labels & {"on-site", "on site", "hybrid"}:
                remote = False
                badge = "On-site role" if labels & {"on-site", "on site"} else "hybrid (Hybrid work arrangement)"
                description = f"LinkedIn workplace: {badge}.\n" + description
            elif "remote" in labels:
                remote = True
    if not isinstance(title, str) or not title.strip() or not isinstance(description, str) or not description.strip():
        raise ValueError("The public page did not expose a readable job posting.")
    if isinstance(tenure, list):
        tenure = ", ".join(str(value) for value in tenure)
    salary = job.get("baseSalary")
    value = salary.get("value") if isinstance(salary, dict) else None
    return dict(title=title.strip()[:300], company=str(company or "")[:200], location=place[:500],
                interval=value.get("unitText", "") if isinstance(value, dict) else "",
                description=readable_text(description)[:100000], job_type=str(tenure),
                remote=remote,
                posted=str(job.get("datePosted") or ""), expires=str(job.get("validThrough") or ""))


def fetch_post(identity):
    # Fetch only canonical posting URLs built by job_link, never arbitrary hosts
    # or a redirect to an unrelated page.
    url = identity[2]
    for _ in range(3):
        with requests.get(url, stream=True, timeout=(4, 8), allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                parts = urlsplit(url)
                if job_link(url) != identity or parts.netloc != parts.hostname:
                    raise ValueError("The board redirected away from the posting.")
                continue
            if response.status_code != 200:
                raise ValueError(f"The job board returned HTTP {response.status_code}.")
            content = bytearray()
            for chunk in response.iter_content(32768):
                content.extend(chunk)
                if len(content) > 3_000_000:
                    raise ValueError("The posting page was too large to read.")
            return extract(bytes(content), identity[0])
    raise ValueError("The board redirected repeatedly.")


def deadline(value):
    if not value:
        return None
    # A date without a time includes the entire final local day.
    end = datetime.fromisoformat(value)
    if len(value) == 10:
        end += timedelta(days=1)
    return timezone.make_aware(end) if timezone.is_naive(end) else end


def assess_post(row):
    blockers = []
    reminders = []
    today = timezone.localdate()
    end = deadline(row.get("expires"))
    if end and end <= timezone.now():
        blockers.append(("Expiry", f"The posting expired on {row['expires'][:10]}."))
    if row.get("posted") and date.fromisoformat(row["posted"][:10]) < today - timedelta(days=LOOKBACK_DAYS):
        blockers.append(("Posting age", f"Outside your {LOOKBACK_DAYS}-day window; posted on {row['posted'][:10]}."))
    if (row["location"] and not AU.search(row["location"]) and not REGIONAL.search(row["location"])
            and not AU_HIRING.search(row["description"])):
        location = row["location"] or "not supplied"
        blockers.append(("Australian eligibility", f"The listed location (“{location}”) does not establish Australian hiring eligibility."))
    issue = role_issue(row["title"], row["description"], re.compile(settings.JOB_TITLE_PATTERN), row.get("company"))
    if issue:
        blockers.append(issue)
    (employment, employment_reason), (remote, remote_reason), client_duty = work_checks("qualify", row, row["description"])
    if client_duty:
        blockers.append(("Consulting or client-facing work", f"“{client_duty}” indicates consulting or direct work with clients."))
    if employment:
        group = blockers if employment == "filtered_employment" else reminders
        group.append(("Permanent employment", employment_reason))
        if employment == "full_time":
            employment = "tenure_check"
    if remote:
        group = blockers if remote == "filtered_remote" else reminders
        group.append(("Remote work", remote_reason))
    return ("rejected" if blockers else remote or employment or "inbox"), blockers, reminders
