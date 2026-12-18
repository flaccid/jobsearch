"""Review candidates against shared opportunities and only the operator's own packets."""
import re
from collections import Counter, defaultdict
from datetime import timedelta
from uuid import uuid4

from django.db import transaction
from django.utils import timezone

from .discovery_input import linkedin_id
from .ingestion import ingest
from .job_search import linkedin_searches
from .matching import career_tags, match_summary, posting, requisition
from .models import Application, DiscoveryBatch, Listing, Opportunity
from .qualification import IMPORTABLE, assess_post, deadline

REVIEW_TIME = timedelta(hours=24)


def company_key(value):
    name = re.sub(r"\b(?:pty ltd|limited|ltd|inc|llc)\.?$", "", value.casefold())
    return re.sub(r"[\W_]+", "", name)


def title_key(value):
    text = re.sub(r"\b(?:fully remote|remote|australia|au|full.time)\b", "", value.casefold())
    return re.sub(r"[\W_]+", "", text)


def phrases(text):
    words = re.findall(r"\w+", text.casefold())[:2500]
    return {tuple(words[i:i+5]) for i in range(len(words) - 4)}


def similarity(candidate, other):
    first, second = candidate["req"], other["req"]
    if first and second:
        return "Same employer and requisition" if first == second else ""
    if candidate["phrases"] and other["phrases"]:
        small = min(len(candidate["phrases"]), len(other["phrases"]))
        if small >= 25 and len(candidate["phrases"] & other["phrases"]) >= small * .75:
            return "Same employer and substantial description overlap"
    if candidate["title"] and candidate["title"] == other["title"]:
        return "Same employer and similar title"
    return ""


def evidence(title, description, ref=""):
    return {"title": title_key(title), "req": ref.upper() or requisition(description),
            "phrases": phrases(description)}


def compare(rows, user):
    """Return reasons for review, not probabilistic scores or automatic merges."""
    if not rows:
        return []
    candidates = {company_key(row["company"]) for row in rows} - {""}
    by_id, by_portal, by_employer = defaultdict(list), defaultdict(list), defaultdict(list)
    jobs = {}
    for job in Opportunity.objects.only("id", "company", "title", "description", "stage", "url").order_by("pk").iterator():
        key = company_key(job.company)
        jobs[job.pk] = {"pk": job.pk, "stage": job.get_stage_display(), "title": job.title}
        if uid := linkedin_id(job.url):
            by_id[uid].append(job.pk)
        if portal := posting(job.url):
            by_portal[portal].append(job.pk)
        if key in candidates:
            by_employer[key].append((job.pk, evidence(job.title, job.description)))
    for key, pk in Listing.objects.filter(board__in=["jobspy:linkedin", "qualify:linkedin", "alert:linkedin"]
                                         ).values_list("external_id", "job_id"):
        by_id[key].append(pk)
    if user:
        for pk, url in Application.objects.filter(release__owner=user).values_list("job_id", "destination"):
            if portal := posting(url):
                by_portal[portal].append(pk)
    tags = career_tags(user) if user else []
    pending = defaultdict(list)
    pending_portals = {}
    results = []
    for row in rows:
        key = row["id"]
        result = {k: row[k] for k in ("id", "url", "title", "company", "location")}
        result.update(reasons=[], matches=[], recommended=False)
        results.append(result)
        portal = posting(row.get("apply_url", ""))
        matches = {pk: "Same LinkedIn ID" for pk in by_id[key]}
        for identifier in (posting(row["url"]), portal):
            for pk in by_portal.get(identifier, []):
                matches.setdefault(pk, "Same posting or application URL")
        exact = bool(matches)
        company = company_key(row["company"])
        info = evidence(row["title"], row["description"], row["requisition"])
        if not exact:
            for pk, other in by_employer.get(company, []):
                if reason := similarity(info, other):
                    matches[pk] = reason
        if matches:
            result["decision"] = "existing" if exact else "possible_duplicate"
            result["matches"] = [{**jobs[pk], "reason": reason} for pk, reason in matches.items()]
            continue
        if not all(row[k] for k in ("title", "company", "description")) or row["description"].endswith(("…", "...")):
            result.update(decision="needs_details", reasons=["Provide the employer, title and full posting text."])
            continue
        stage, blockers, checks = assess_post(row)
        result["reasons"] = [f"{label}: {reason}" for label, reason in blockers + checks]
        if stage not in IMPORTABLE:
            result["decision"] = "excluded"
            continue
        sibling = pending_portals.get(portal) or next(
            (uid for uid, other in pending[company] if similarity(info, other)), None)
        if sibling:
            result.update(decision="possible_duplicate", reasons=[f"Compare LinkedIn job {sibling} in this batch."])
            continue
        if company:
            pending[company].append((key, info))
        if portal:
            pending_portals[portal] = key
        summary = match_summary(Opportunity(**{k: row[k] for k in ("title", "company", "description", "location")}), tags)
        result.update(decision="new", stage=stage, tags=summary["tags"][:5],
                      recommended=stage == "inbox" and bool(summary["infrastructure"] or summary["tags"]))
        if summary["duty"]:
            result["reasons"].append(f"Engineering evidence: {summary['duty']}")
    return results


def report(payload, user):
    rows = compare(payload["jobs"], user)
    searches = [{"term": term, "url": url, "supplied": term in payload["queries"]}
                for term, url in linkedin_searches().items()]
    return {"seen": payload["seen"], "unique": len(rows), "repeated": payload["seen"] - len(rows),
            "counts": dict(Counter(row["decision"] for row in rows)), "searches": searches,
            "warnings": payload["warnings"], "results": rows}


def save_batch(user, payload):
    if not payload["jobs"]:
        raise ValueError("No readable LinkedIn jobs. The previous review was kept.")
    batch, _ = DiscoveryBatch.objects.update_or_create(
        owner=user, defaults={"token": uuid4(), "payload": payload})
    return batch


def current_batch(user, token=None):
    batch = DiscoveryBatch.objects.filter(owner=user, created__gt=timezone.now() - REVIEW_TIME).first()
    if token is not None and (not batch or not token or str(batch.token) != token):
        raise ValueError("Review missing, replaced or expired. Preview the current results first.")
    return batch


@transaction.atomic
def commit_batch(user, token, selected, earmark):
    if not selected or not earmark <= selected:
        raise ValueError("Select jobs to import. Earmarks must be selected for import too.")
    batch = current_batch(user, token)
    # Recheck inside SQLite's IMMEDIATE transaction, including imports since preview.
    eligible = {r["id"]: r for r in compare(batch.payload["jobs"], user) if r["decision"] == "new"}
    if not selected <= eligible.keys():
        raise ValueError("Selection changed or includes blocked jobs. Review again; nothing was imported.")
    if any(eligible[key]["stage"] != "inbox" for key in earmark):
        raise ValueError("Resolve employment and remote checks before earmarking.")
    imported = {}
    for row in batch.payload["jobs"]:
        key = row["id"]
        if key not in selected:
            continue
        fields = {k: row[k] for k in ("title", "company", "location", "description", "url")}
        if row["job_type"]:
            fields["description"] = f"Employment type: {row['job_type']}\n\n{fields['description']}"
        if row["requisition"]:
            fields["description"] += f"\nRequisition: {row['requisition']}"
        stage = "earmarked" if key in earmark else eligible[key]["stage"]
        ingest("qualify:linkedin", key, fields, initial_stage=stage, expires_at=deadline(row["expires"]))
        imported[key] = Listing.objects.get(board="qualify:linkedin", external_id=key).job_id
    return imported
