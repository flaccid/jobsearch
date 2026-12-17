"""Read-only source adapters for the local comparison pilot."""
import csv
import hashlib
from itertools import product
import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from time import sleep
from urllib.parse import urlsplit

import requests
from django.conf import settings

from .descriptions import readable_text
from .eligibility import AU, REGIONAL
from .job_search import ENGINEERING_DUTIES, FULLY_REMOTE, LOOKBACK_DAYS, PERMANENT, QUERIES, role_issue, title_matches, work_filter

DIRECTORIES = {
    "StoreSignal (CC BY 4.0)": "https://raw.githubusercontent.com/storesignalhq/ats-job-boards/14cf3b86605bbba1a9f10349ec6099e3f821daa4/boards.csv",
    "DataKit (CC0)": "https://raw.githubusercontent.com/datakit457/ats-company-slugs/ced2bbe55b00c3673ccd3ac59714650f7a26b443/data/boards.csv",
}


def listing_id(value):
    identity = str(value)
    return hashlib.sha256(identity.encode()).hexdigest() if len(identity) > 100 else identity


class SourceError(Exception):
    def __init__(self, message, retry_at=None):
        super().__init__(message)
        self.retry_at = retry_at


def fetch(url, **params):
    # Never log query strings: Adzuna supplies credentials as parameters.
    try:
        response = requests.get(url, params=params, timeout=(5, 20))
    except requests.RequestException as exc:
        raise SourceError(f"{urlsplit(url).hostname}: {type(exc).__name__}") from None
    if response.status_code == 429:
        retry = response.headers.get("Retry-After", "86400")
        try:
            until = datetime.now(timezone.utc) + timedelta(seconds=int(retry))
        except ValueError:
            try:
                until = parsedate_to_datetime(retry)
            except (TypeError, ValueError):
                until = datetime.now(timezone.utc) + timedelta(days=1)
        raise SourceError("HTTP 429: deferred", until.isoformat())
    if response.status_code != 200:
        raise SourceError(f"HTTP {response.status_code}")
    return response


def screen_boards(known, history, budget, employers):
    tokens = {}
    for source, url in DIRECTORIES.items():
        for row in csv.DictReader(fetch(url).text.splitlines()):
            slug = row["slug"].lower()
            if row["ats"] == "greenhouse" and re.fullmatch(r"[a-z0-9-]{1,100}", slug):
                tokens.setdefault(slug, []).append(source)
    preferred = ["cultureamp", "mongodb", "datadog", "gitlab", "elastic"]
    candidates = sorted(tokens, key=lambda slug: (slug not in employers, slug not in preferred, slug))
    for slug in candidates:
        if slug in known or slug in history:
            continue
        if budget < 2:
            break
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}"
        check = {"slug": slug, "sources": tokens[slug], "checked": datetime.now(timezone.utc).isoformat()}
        try:
            budget -= 1
            sleep(1)
            jobs = fetch(url + "/jobs").json()["jobs"]
            au = [j for j in jobs if j.get("internal_job_id") and AU.search(j["location"]["name"])]
            check.update(total=len(jobs), australian=len(au))
            if au:
                budget -= 1
                sleep(1)
                check["company"] = fetch(url).json()["name"]
                example = max(au, key=lambda j: (
                    title_matches(j["title"], re.compile(settings.JOB_TITLE_PATTERN)),
                    "remote" in j["location"]["name"].lower(),
                ))
                check.update(title=example["title"], location=example["location"]["name"], url=example["absolute_url"])
        except SourceError as exc:
            if str(exc) != "HTTP 404":
                raise
            check["error"] = "HTTP 404"
        yield check


def lever():
    for slug, company in (("megaport", "Megaport"), ("envato-2", "Envato")):
        for page in range(4):
            jobs = fetch(f"https://api.lever.co/v0/postings/{slug}", mode="json", limit=100, skip=100*page).json()
            for j in jobs:
                c = j["categories"]
                description = "\n".join([j.get("descriptionPlain", ""), j.get("additionalPlain", ""),
                                         *(readable_text(item["content"]) for item in j.get("lists", []))])
                yield dict(id=j["id"], url=j["hostedUrl"], title=j["text"], company=company,
                           location=", ".join(c.get("allLocations") or [c.get("location", "")]),
                           tenure=c.get("commitment", ""), workplace=j.get("workplaceType", ""),
                           au=(j.get("country") or "").upper() == "AU" or bool(AU.search(c.get("location") or "")),
                           published=(j.get("createdAt") or 0)/1000, text=description)
            if len(jobs) < 100:
                break
        else:
            raise SourceError(f"{company}: pagination cap reached; partial coverage")


def himalayas():
    for term in QUERIES:
        jobs = fetch("https://himalayas.app/jobs/api/search", q=term, country="AU",
                     exclude_worldwide="true", sort="recent", page=1).json()["jobs"]
        for j in jobs:
            yield dict(id=j["guid"], url=j["applicationLink"], title=j["title"], company=j["companyName"],
                       location=", ".join(j["locationRestrictions"]), au="Australia" in j["locationRestrictions"],
                       tenure=j["employmentType"], workplace="remote", published=j["pubDate"],
                       expires=j.get("expiryDate"), text=readable_text(j["description"]))
        sleep(1)


def adzuna():
    if not all(os.environ.get(k) for k in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")):
        raise SourceError("Not configured: requires ADZUNA_APP_ID and ADZUNA_APP_KEY")
    for contract_filter, term in product(("permanent", "full_time"), QUERIES):
        jobs = fetch("https://api.adzuna.com/v1/api/jobs/au/search/1", app_id=os.environ["ADZUNA_APP_ID"],
                     app_key=os.environ["ADZUNA_APP_KEY"], what=term, **{contract_filter: 1}, max_days_old=LOOKBACK_DAYS,
                     sort_by="date", results_per_page=20).json()["results"]
        for j in jobs:
            place = j.get("location") or {}
            location = place.get("display_name") or ", ".join(place.get("area") or [])
            tenure = " ".join(filter(None, [j.get("contract_type"), j.get("contract_time")]))
            yield dict(id=str(j["id"]), url=j["redirect_url"], title=j["title"], company=(j.get("company") or {}).get("display_name", ""),
                       location=location, au=bool(AU.search(location)), tenure=tenure,
                       workplace="", published=datetime.fromisoformat(j["created"].replace("Z", "+00:00")).timestamp(),
                       text=readable_text(j["description"]))
        sleep(1)


def assess(job, now, *, allow_unknown_tenure=False):
    if not isinstance(job.get("url"), str) or urlsplit(job["url"]).scheme != "https":
        return "missing secure posting link"
    if job.get("expires") and job["expires"] <= now.timestamp():
        return "expired"
    if not job["published"] or not (now - timedelta(days=LOOKBACK_DAYS)).timestamp() <= job["published"] <= now.timestamp():
        return "outside posting window"
    if not job["au"] and not REGIONAL.search(job["location"]):
        return "AU eligibility unconfirmed"
    title, text = job["title"], job["text"]
    if role_issue(title, text, re.compile(settings.JOB_TITLE_PATTERN), job.get("company")):
        return "outside role families"
    row = dict(title=title, company=job.get("company"), location=job["location"], job_type=job["tenure"],
               remote=job["workplace"] == "remote")
    if job["workplace"] in ("on-site", "onsite"):
        return "filtered_remote"
    detail = f"{job['tenure']}\n{text}"
    if job["workplace"] == "hybrid":
        detail += "\nWorkplace label: Hybrid work arrangement."
    return work_filter("pilot", row, detail, allow_unknown_tenure=allow_unknown_tenure) or "review"


def evidence(job):
    result = {"employment": job["tenure"], "workplace": job["workplace"]}
    for name, pattern in (("tenure_quote", PERMANENT), ("remote_quote", FULLY_REMOTE), ("duties_quote", ENGINEERING_DUTIES)):
        match = pattern.search(job["text"])
        if match:
            result[name] = " ".join(job["text"][max(0, match.start()-55):match.end()+95].split())
    return result
