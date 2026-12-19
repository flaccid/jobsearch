"""Optional local connector. Keep the provider key outside JobSearch and its database."""
import argparse
import fcntl
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import requests

from .alerts import job_link
from .job_search import QUERIES


API = "https://api.theirstack.com/v1"

# TheirStack matches title words in any order, so "Systems Engineer" also
# returns systems safety roles. Keep generic IT systems and cloud roles in scope.
EXCLUDED_TITLES = [
    "systems safety", "system safety", "safety engineer", "maritime", "naval",
    "defence", "defense", "avionics", "rail signalling", "mechanical systems",
    "electrical systems", "weapons systems",
]
EXCLUDED_PHRASES = [
    "defence capability", "defense capability", "NV1 security clearance",
    "NV2 security clearance", "systems safety assurance",
]


def balance(key):
    response = requests.get(f"{API}/billing/credit-balance", headers={"Authorization": f"Bearer {key}"},
                            timeout=(5, 15), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"TheirStack balance HTTP {response.status_code}; no search attempted.")
    left = response.json()["credits_left"]
    if type(left) is not int or left < 0:
        raise ValueError("Invalid TheirStack balance; no search attempted.")
    return left


def checkpoint(path, state):
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def collect(key, days, pages, path, daily_limit=10, *, daily=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_text()) if path.exists() else {}
        now = datetime.now(timezone.utc)
        # Check under the same lock as the reservation, including empty exports.
        if daily and (last := state.get("last")):
            zone = ZoneInfo("Australia/Sydney")
            fetched = datetime.fromisoformat(last["fetched_at"])
            if fetched.astimezone(zone).date() == now.astimezone(zone).date():
                return {**last, "reused": True, "credits_charged": 0}
        return search(key, days, pages, path, daily_limit, state, now)


def search(key, days, pages, path, daily_limit, state, now):
    today = now.date().isoformat()
    if state.get("day") != today:
        state.update(day=today, used=0)
    if state["used"] >= daily_limit:
        raise ValueError("Daily limit reached. Retry after 00:00 UTC. --replay reads the previous export only.")
    left = balance(key)
    if not left:
        raise ValueError("No TheirStack credits left. No search attempted.")
    # Hold the lower bound while draining a capped search. A moving date
    # window would quietly drop the oldest unpaid jobs before the next run.
    start = (now.date() - timedelta(days=days)).isoformat()
    state.setdefault("posted", min(start, state.get("since", start)[:10]))
    seen = set(state.get("ids", []))
    jobs = []
    skipped = 0
    charged = 0
    for page in range(pages):
        limit = min(25, daily_limit - state["used"], left)
        if limit <= 0:
            break
        filters = {"job_title_or": list(QUERIES), "job_country_code_or": ["AU"],
                   "job_title_not": EXCLUDED_TITLES, "job_description_contains_not": EXCLUDED_PHRASES,
                   "workplace_types_or": ["remote"], "url_domain_or": ["linkedin.com"],
                   "is_closed": False, "posted_at_gte": state["posted"], "page": 0, "limit": limit,
                   "job_id_not": sorted(seen)}
        if state.get("since"):
            filters["discovered_at_gte"] = state["since"]
        # Reserve before sending: a timeout may still have spent the credits.
        state["used"] += limit
        checkpoint(path, state)
        response = requests.post(
            f"{API}/jobs/search",
            headers={"Authorization": f"Bearer {key}"},
            json=filters,
            timeout=(5, 45), allow_redirects=False,
        )
        if response.status_code != 200:
            if 400 <= response.status_code < 500:
                state["used"] -= limit
                checkpoint(path, state)
            # A failed page is not evidence of zero matches. Never echo provider bodies.
            raise ValueError(f"TheirStack HTTP {response.status_code}; search incomplete.")
        result = response.json()
        rows = result["data"]
        if not isinstance(rows, list) or len(rows) > limit or any(type(r.get("id")) is not int for r in rows):
            raise ValueError("Invalid TheirStack results.")
        cost = int(response.headers.get("X-Credits-Charged", len(rows)))
        left = int(response.headers.get("X-Credits-Remaining", left - cost))
        if cost < 0 or left < 0:
            raise ValueError("Invalid TheirStack metering.")
        state["used"] += cost - limit
        charged += cost
        for item in rows:
            repeated = item["id"] in seen
            seen.add(item["id"])
            if repeated or item.get("has_blurred_data") or item.get("closed_at"):
                skipped += 1
                continue
            identity = next((link for url in (item.get("source_url"), item.get("url"))
                             if (link := job_link(url or "")) and link[0] == "linkedin"), None)
            if not identity:
                skipped += 1
                continue
            destination = item.get("final_url") or item.get("url") or ""
            jobs.append(dict(url=identity[2], title=item.get("job_title"), company=item.get("company"),
                             location=item.get("location") or item.get("country"), posted=item.get("date_posted"),
                             remote=item.get("remote"), job_type=", ".join(item.get("employment_statuses") or []),
                             description=item.get("description"), apply_url=destination.split("?")[0].split("#")[0]))
        meta = result.get("metadata") or {}
        total = meta.get("total_results")
        more = len(rows) < total if isinstance(total, int) else len(rows) == limit
        truncated = more or bool(meta.get("truncated_results"))
        if truncated:
            state["ids"] = sorted(seen)
        else:
            # Exclude the last page at the inclusive timestamp boundary.
            state.update(since=now.isoformat(), ids=[item["id"] for item in rows])
            state.pop("posted")
        state["last"] = {"jobs": jobs, "provider": "TheirStack", "queries": list(QUERIES),
                         "posted_from": filters["posted_at_gte"], "fetched_at": now.isoformat(),
                         "pages": page + 1, "skipped": skipped, "truncated": truncated,
                         "credits_charged": charged, "credits_left": left, "daily_used": state["used"]}
        checkpoint(path, state)
        if not truncated or len(rows) < limit:
            break
    return state["last"]


def main():
    parser = argparse.ArgumentParser(description="Export licensed Australian remote LinkedIn results as JSON.")
    parser.add_argument("--days", type=int, choices=range(1, 61), metavar="DAYS", default=3)
    parser.add_argument("--pages", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--daily-limit", type=int, choices=range(1, 126), default=10, metavar="CREDITS")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--daily", action="store_true", help="Reuse today's export (Australia/Sydney) if available")
    mode.add_argument("--balance", action="store_true", help="Check remaining credits without searching")
    mode.add_argument("--replay", action="store_true", help="Read the last successful export offline")
    args = parser.parse_args()
    path = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "jobsearch/theirstack.json"
    key = os.environ.get("THEIRSTACK_API_KEY")
    if not key and not args.replay:
        parser.error("Set THEIRSTACK_API_KEY in your local environment.")
    try:
        if args.replay:
            if not path.exists() or not (output := json.loads(path.read_text()).get("last")):
                raise ValueError("No saved TheirStack export.")
        elif args.balance:
            output = {"credits_left": balance(key)}
        else:
            output = collect(key, args.days, args.pages, path, args.daily_limit, daily=args.daily)
    except (requests.RequestException, KeyError, AttributeError, TypeError, json.JSONDecodeError):
        parser.exit(1, "TheirStack request failed or returned invalid data; search incomplete.\n")
    except OSError:
        parser.exit(1, "Could not read or save TheirStack state; check permissions.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    json.dump(output, sys.stdout)
    print()


if __name__ == "__main__":
    main()
