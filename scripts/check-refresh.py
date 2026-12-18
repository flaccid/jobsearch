"""Audit one scheduled production refresh without printing provider or applicant data."""
import argparse
import json
import re
import subprocess
from datetime import date
from uuid import UUID


def kubectl(*args):
    result = subprocess.run(["kubectl", "-n", "jobsearch", *args], capture_output=True, timeout=60)
    if result.returncode:
        raise SystemExit(f"kubectl {args[0]} failed. Check cluster access and Job history.")
    return result.stdout.decode(errors="replace")


def owned(resource, uid):
    return any(ref.get("controller") and ref["uid"] == uid
               for ref in resource["metadata"].get("ownerReferences", []))


def totals(log):
    pairs = re.findall(r"^Verified (backup|restore): ([0-9]+ submitted, [0-9]+ receipts, "
                       r"[0-9]+ archived screenshots, [0-9]+ submitted files)$", log, re.M)
    if len(pairs) != 2 or {kind for kind, _ in pairs} != {"backup", "restore"} or pairs[0][1] != pairs[1][1]:
        raise SystemExit("Missing or inconsistent backup and restore evidence.")
    return pairs[0][1]


def coverage(log, provider):
    prefix = f"jobspy:{provider}: "
    lines = [line[len(prefix):] for line in log.splitlines() if line.startswith(prefix)]
    searches = sum(line.startswith("{'new': ") for line in lines)
    if lines == ["scheduled searches disabled"]:
        return "manual only (scheduled searches disabled)"
    if lines == ["already searched today"]:
        return "already searched today (no new requests)"
    if any("24-hour provider cooldown" in line or "incomplete coverage" in line for line in lines):
        return f"incomplete (cooldown), {searches} attempted"
    if not searches:
        raise SystemExit(f"No coverage evidence for {provider}.")
    return f"{searches} searches logged, no cooldown reported"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat, help="UTC date (YYYY-MM-DD)")
    scheduled = f"{parser.parse_args().day}T20:30:00Z"
    cron = json.loads(kubectl("get", "cronjob", "jobsearch-refresh", "-o", "json"))
    jobs = [job for job in json.loads(kubectl("get", "jobs", "-o", "json"))["items"]
            if owned(job, cron["metadata"]["uid"]) and
            job["metadata"].get("annotations", {}).get("batch.kubernetes.io/cronjob-scheduled-timestamp") == scheduled]
    if len(jobs) != 1:
        raise SystemExit("Expected one retained refresh Job at the scheduled time.")
    job = jobs[0]
    uid = str(UUID(job["metadata"]["uid"]))
    image = job["spec"]["template"]["spec"]["containers"][0]["image"]
    if not re.search(r"@sha256:[0-9a-f]{64}$", image):
        raise SystemExit("Refresh image is not digest-pinned.")
    status = job["status"]
    print(scheduled, job["metadata"]["name"], image, flush=True)
    pods = [pod for pod in json.loads(kubectl("get", "pods", "-l", f"batch.kubernetes.io/controller-uid={uid}",
                                              "-o", "json"))["items"] if owned(pod, uid)]
    if not pods or len(pods) != status.get("succeeded", 0) + status.get("failed", 0):
        raise SystemExit("Attempts are still active or some pod history is unavailable.")
    summaries = set()
    hashes = []
    successful = []
    for pod in pods:
        log = kubectl("logs", pod["metadata"]["name"])
        summaries.add(totals(log))
        hashes.append(re.findall(r"^Snapshot SHA-256: ([0-9a-f]{64})$", log, re.M))
        if pod["status"]["phase"] == "Succeeded":
            successful.append(log)
    if len(summaries) != 1:
        raise SystemExit("Totals changed between attempts.")
    print(f"{len(pods)} matching backup/restore pairs:", summaries.pop(), flush=True)
    if not status.get("completionTime") or len(successful) != 1 or status.get("succeeded") != 1:
        raise SystemExit("Scheduled refresh did not complete successfully.")
    for provider in ("seek", "linkedin"):
        print(provider, coverage(successful[0], provider))
    snapshot = f"/data/backups/inbox-job-{uid}.sqlite3"
    checksum = kubectl("exec", "deploy/jobsearch", "--", "sha256sum", snapshot).split()[0]
    if any(attempt != [checksum] for attempt in hashes):
        raise SystemExit("Missing or inconsistent snapshot digest across attempts and retained file.")
    print("Completed", status["completionTime"], "with matching snapshot", snapshot)


if __name__ == "__main__":
    main()
