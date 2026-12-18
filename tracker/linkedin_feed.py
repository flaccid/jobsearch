"""Optional local connector. Keep the provider key outside JobSearch and its database."""
import argparse
import json
import os
import sys

import requests

from .alerts import job_link
from .job_search import QUERIES


def collect(key, days, pages):
    jobs = []
    skipped = 0
    truncated = False
    for page in range(pages):
        response = requests.post(
            "https://api.theirstack.com/v1/jobs/search",
            headers={"Authorization": f"Bearer {key}"},
            json={"job_title_or": list(QUERIES), "job_country_code_or": ["AU"],
                  "workplace_types_or": ["remote"], "url_domain_or": ["linkedin.com"],
                  "is_closed": False, "posted_at_max_age_days": days, "page": page, "limit": 25},
            timeout=(5, 45), allow_redirects=False,
        )
        if response.status_code != 200:
            # A failed page is not evidence of zero matches. Never echo provider bodies.
            raise ValueError(f"TheirStack HTTP {response.status_code}; search incomplete.")
        result = response.json()
        rows = result["data"]
        if not isinstance(rows, list):
            raise ValueError("Invalid TheirStack results.")
        for item in rows:
            if item.get("has_blurred_data") or item.get("closed_at"):
                skipped += 1
                continue
            identity = next((link for url in (item.get("source_url"), item.get("url"))
                             if (link := job_link(url or "")) and link[0] == "linkedin"), None)
            if not identity:
                skipped += 1
                continue
            jobs.append(dict(url=identity[2], title=item.get("job_title"), company=item.get("company"),
                             location=item.get("location") or item.get("country"), posted=item.get("date_posted"),
                             remote=item.get("remote"), job_type=", ".join(item.get("employment_statuses") or []),
                             description=item.get("description"), apply_url=item.get("final_url") or item.get("url")))
        meta = result.get("metadata") or {}
        total = meta.get("total_results")
        more = (page + 1) * 25 < total if isinstance(total, int) else len(rows) == 25
        truncated = truncated or bool(meta.get("truncated_results"))
        if not more or len(rows) < 25:
            break
    return {"jobs": jobs, "provider": "TheirStack", "queries": list(QUERIES), "days": days,
            "pages": page + 1, "skipped": skipped, "truncated": truncated or more}


def main():
    parser = argparse.ArgumentParser(description="Export licensed Australian remote LinkedIn results as JSON.")
    parser.add_argument("--days", type=int, choices=range(1, 61), metavar="DAYS", default=3)
    parser.add_argument("--pages", type=int, choices=range(1, 6), default=1)
    args = parser.parse_args()
    key = os.environ.get("THEIRSTACK_API_KEY")
    if not key:
        parser.error("Set THEIRSTACK_API_KEY in your local environment.")
    try:
        output = collect(key, args.days, args.pages)
    except (requests.RequestException, KeyError, AttributeError, TypeError, json.JSONDecodeError):
        parser.exit(1, "TheirStack request failed or returned invalid data; search incomplete.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    json.dump(output, sys.stdout)
    print()


if __name__ == "__main__":
    main()
