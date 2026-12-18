"""Parse supplied results offline. Never load external resources or follow links."""
import json
import re
from datetime import date, datetime
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup

from .alerts import job_link
from .descriptions import readable_text
from .job_search import QUERIES
from .matching import posting
from .qualification import extract

MAX_BYTES = 12 * 1024 * 1024
MAX_JOBS = 250


def linkedin_id(url):
    if not isinstance(url, str):
        return None
    direct = job_link(url)
    if direct and direct[0] == "linkedin" and re.fullmatch(r"[0-9]{1,20}", direct[1]):
        return direct[1]
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme == "https" and parts.hostname in {"linkedin.com", "www.linkedin.com", "au.linkedin.com"}:
        selected = parse_qs(parts.query).get("currentJobId", [""])[0]
        if parts.path.startswith("/jobs/") and re.fullmatch(r"[0-9]{1,20}", selected):
            return selected


def saved_html(text):
    page = BeautifulSoup(text, "html.parser")
    for tag in page(["script", "style", "template", "noscript"]):
        tag.decompose()
    records = []
    for link in page.select("a[href]"):
        url = urljoin("https://www.linkedin.com/", link["href"])
        if not linkedin_id(url):
            continue
        card = link.find_parent("li") or link.parent
        item = {"url": url}
        for field, selector in (
            ("title", ".base-search-card__title, .job-card-list__title, .job-card-list__title--link strong"),
            ("company", ".base-search-card__subtitle, .job-card-container__primary-description, .artdeco-entity-lockup__subtitle"),
            ("location", ".job-search-card__location, .job-card-container__metadata-item, .artdeco-entity-lockup__caption"),
        ):
            node = card.select_one(selector)
            if node:
                item[field] = node.get_text(" ", strip=True)
        records.append(item)
    canonical = page.select_one('link[rel="canonical"][href], meta[property="og:url"][content]')
    url = (canonical.get("href") or canonical.get("content")) if canonical else ""
    if job_link(url) and linkedin_id(url):
        try:
            records.insert(0, {"url": url, **extract(text, "linkedin")})
        except (ValueError, TypeError, AttributeError, RecursionError):
            records.insert(0, {"url": url})
    term = parse_qs(urlsplit(url).query).get("keywords", [""])[0] if url else ""
    return records, term if term in QUERIES and records else None


def clean(item):
    if isinstance(item, str):
        item = {"url": item}
    if not isinstance(item, dict):
        raise ValueError("Each result must be a job URL or JSON object.")
    key = linkedin_id(item.get("url"))
    if not key:
        raise ValueError("Expected a LinkedIn posting URL with a numeric job ID.")
    row = {"id": key, "url": f"https://www.linkedin.com/jobs/view/{key}/"}
    for field, limit in (("title", 300), ("company", 200), ("location", 500), ("description", 100000),
                         ("job_type", 150), ("posted", 40), ("expires", 40), ("requisition", 100), ("interval", 50)):
        value = item.get(field) or ""
        if not isinstance(value, str) or len(value) > limit or re.search(r"[\0\ud800-\udfff]", value):
            raise ValueError(f"Invalid {field} for LinkedIn job {key}.")
        row[field] = value.strip()
    for field in ("posted", "expires"):
        if row[field]:
            try:
                value = row[field]
                if field == "expires" and len(value) > 10:
                    row[field] = datetime.fromisoformat(value).isoformat()
                else:
                    row[field] = date.fromisoformat(value[:10]).isoformat()
                if row[field].startswith("9999-"):
                    raise ValueError
            except ValueError:
                raise ValueError(f"Use YYYY-MM-DD for {field} on job {key}.") from None
    row["remote"] = item.get("remote") is True
    row["description"] = readable_text(row["description"])
    apply_url = item.get("apply_url")
    if isinstance(apply_url, str) and posting(apply_url):
        row["apply_url"] = apply_url.split("?")[0].split("#")[0]
    return row


def parse_inputs(documents):
    jobs, queries, warnings = {}, set(), []
    size = seen = 0
    for number, raw in enumerate(documents, 1):
        size += len(raw)
        if size > MAX_BYTES:
            raise ValueError("Split the input into batches of up to 12 MiB.")
        try:
            text = raw.decode("utf-8-sig").strip()
        except UnicodeDecodeError:
            raise ValueError(f"Input {number}: use UTF-8 HTML, JSON or plain text.") from None
        if text.startswith(("[", "{")):
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):
                raise ValueError(f"Input {number}: invalid JSON.") from None
            if isinstance(data, dict) and "jobs" in data:
                items = data["jobs"]
                terms = data.get("queries", [])
                if not isinstance(terms, list) or any(term not in QUERIES for term in terms):
                    raise ValueError("Use the exact search names from Discovery for queries.")
                queries.update(terms)
                if data.get("truncated"):
                    warnings.append(f"Input {number}: partial provider results (page or credit limit).")
                if data.get("skipped"):
                    warnings.append(f"Input {number}: some provider rows were closed, blurred or lacked LinkedIn IDs.")
            else:
                items = data if isinstance(data, list) else [data]
        elif text.startswith("<"):
            items, term = saved_html(text)
            if term:
                queries.add(term)
            warnings.append(f"Input {number}: saved HTML covers only links present in the file.")
        else:
            items = [line.strip() for line in text.splitlines() if line.strip()]
        if not isinstance(items, list):
            raise ValueError(f"Input {number}: jobs must be a list.")
        if not items:
            warnings.append(f"Input {number}: no job links supplied or readable.")
        for item in items:
            row = clean(item)
            seen += 1
            prior = jobs.get(row["id"])
            if not prior or (len(row["description"]), bool(row["company"]), bool(row["title"])) > (
                    len(prior["description"]), bool(prior["company"]), bool(prior["title"])):
                jobs[row["id"]] = row
            if len(jobs) > MAX_JOBS:
                raise ValueError(f"Split the input into batches of up to {MAX_JOBS} unique jobs.")
    return {"jobs": list(jobs.values()), "seen": seen, "queries": [q for q in QUERIES if q in queries],
            "warnings": warnings}
