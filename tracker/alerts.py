"""Offline capture of individual job links in saved alert messages."""
import re
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone

MAX_BYTES = 5 * 1024 * 1024


def job_link(url):
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme != "https":
        return None
    if host in {"www.seek.com.au", "seek.com.au", "au.seek.com"}:
        match = re.fullmatch(r"/job/(\d+)/?", parts.path)
        if match:
            return "seek", match[1], f"https://www.seek.com.au/job/{match[1]}"
    if host in {"www.linkedin.com", "au.linkedin.com", "linkedin.com"}:
        match = re.fullmatch(r"/(?:comm/)?jobs/view/(?:[^/]+-)?(\d+)/?", parts.path)
        if match:
            return "linkedin", match[1], f"https://www.linkedin.com/jobs/view/{match[1]}/"
    return None


class AlertLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.href = None
        self.label = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, data):
        if self.href:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append((self.href, " ".join(self.label).strip()))
            self.href = None


def parse_alert(payload):
    message = BytesParser(policy=policy.default).parsebytes(payload)
    links = []
    for subtype in ("html", "plain"):
        part = message.get_body(preferencelist=(subtype,))
        if part is None:
            continue
        text = part.get_content()
        if subtype == "html":
            parser = AlertLinks()
            parser.feed(text)
            parser.close()
            links.extend(parser.links)
        else:
            links.extend((url.rstrip(".,;)"), "") for url in re.findall(r'https://[^\s<>"\]]+', text))
    jobs = {}
    for url, label in links:
        identity = job_link(url)
        if identity:
            label = " ".join(label.split())[:300]
            if label.lower().startswith("http") or label.lower() in {"apply", "apply now", "view job"}:
                label = ""
            if not jobs.get(identity):
                jobs[identity] = label
    return jobs


def import_alert(stream):
    from .ingestion import ingest
    from .models import ImportRun, Listing, Opportunity

    run = ImportRun.objects.create(board="saved alerts")
    counts = dict(new=0, changed=0, unchanged=0)
    try:
        payload = stream.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("Message exceeds the 5 MiB limit.")
        try:
            jobs = parse_alert(payload)
        except (ValueError, LookupError, TypeError, AssertionError) as exc:
            raise ValueError("Could not decode this email.") from exc
        if not jobs:
            raise ValueError("No supported direct SEEK or LinkedIn job links found.")
        with transaction.atomic():
            for (provider, external_id, url), title in jobs.items():
                board = f"alert:{provider}"
                if not title:
                    listing = Listing.objects.select_related("job").filter(board=board, external_id=external_id).first()
                    if listing:
                        title = listing.job.title
                    else:
                        titles = list(Opportunity.objects.filter(url=url, listings__isnull=True)
                                      .values_list("title", flat=True)[:2])
                        title = titles[0] if len(titles) == 1 else f"{provider.upper()} job {external_id}"
                counts[ingest(board, external_id, {"url": url, "title": title})] += 1
    except ValueError as exc:
        run.error = str(exc)
        raise
    except Exception:
        run.error = "Alert import failed."
        raise
    finally:
        run.finished = timezone.now()
        run.counts = {} if run.error else counts
        run.save()
    return counts
