"""Compare daily snapshots without calling providers or changing review decisions."""
import json
from datetime import date, timedelta
from hashlib import sha256

from .matching import posting
from .models import Listing
from .pilot import listing_id


FEEDS = ("lever", "himalayas", "adzuna")


def fingerprint(value):
    return sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest() if value else None


def comparison_keys(url, company, title):
    pair = [" ".join(value.casefold().split()) for value in (company, title)] if company and title else None
    return {"link": fingerprint(url), "posting": fingerprint(posting(url)) if url else None, "pair": fingerprint(pair)}


def observation(job):
    """Use the same comparison keys for historical reports and minimized observations."""
    if "source_key" in job:
        return job
    return {"source_key": fingerprint(listing_id(job["id"])),
            **comparison_keys(job["url"], job["company"], job["title"])}


def review_window(paths, selected, user, live):
    end = date.fromisoformat(selected)
    start = end - timedelta(days=6)
    reports = [json.loads(path.read_text()) for key, path in paths.items() if start.isoformat() <= key <= selected]
    baseline = [row for report in reports for row in report.get("baseline_keys", [])]
    baseline.extend(comparison_keys(row["job__url"], row["job__company"], row["job__title"])
                    for report in reports for row in report.get("baseline", []))
    urls = {row["link"] for row in baseline} - {None}
    postings = {row["posting"] for row in baseline} - {None}
    pairs = {row["pair"] for row in baseline} - {None}
    rows = []
    feeds = (*FEEDS, "ashby") if any("ashby" in r.get("sources", {}) for r in reports) else FEEDS
    for source in feeds:
        results = [report["sources"][source] for report in reports if source in report.get("sources", {})]
        complete = sum(bool(result.get("complete")) for result in results)
        observations = [job for result in results for job in result.get("observations", result.get("candidates", []))]
        ids, exact, possible = set(), set(), set()
        for candidate in observations:
            job = observation(candidate)
            key = job["source_key"]
            ids.add(key)
            if job["link"] in urls or job["posting"] in postings:
                exact.add(key)
            elif job["pair"] in pairs:
                possible.add(key)
        unmatched = ids - exact - possible
        row = {
            "source": source, "complete": complete, "partial": len(results) - complete,
            "missing": 7 - len(results), "seen": len(observations), "distinct": len(ids),
            "exact": len(exact), "possible": len(possible - exact), "unmatched": len(unmatched),
        }
        if live:
            listings = Listing.objects.filter(board=f"feed:{source}") if unmatched else Listing.objects.none()
            qualified, submitted = set(), set()
            for external_id, pk, eligibility, owner, sent in listings.values_list(
                "external_id", "job_id", "job__eligibility", "job__application__release__owner_id", "job__application__submitted"
            ).iterator():
                if fingerprint(external_id) not in unmatched:
                    continue
                if eligibility == "remote_au":
                    qualified.add(pk)
                if sent and owner == user.pk:
                    submitted.add(pk)
            row.update(qualified=len(qualified), submitted=len(submitted))
        rows.append(row)
    return {"start": start, "end": end, "rows": rows}
