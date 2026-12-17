"""Import a reviewed resume-cv release without running the uploaded source."""
import hashlib
import json
import re
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from pypdf import PdfReader


DOCUMENTS = ("resume", "cv")
FILES = {f"{key}.{ext}" for key in DOCUMENTS for ext in ("md", "pdf")}
MAX_PDF = 5 * 1024 * 1024
TAGS = (
    "AWS", "Azure", "Google Cloud", "GCP", "EKS", "GKE", "Terraform", "Kubernetes", "KubeVirt",
    "GitOps", "Argo CD", "GitLab", "CI/CD", "Docker", "Rancher", "Helm", "Go", "Python", "Java",
    "security", "IAM", "KMS", "OIDC", "RBAC", "FinOps", "Bedrock", "LiteLLM", "AI", "API",
    "platform", "automation", "infrastructure", "DevOps", "networking", "mentoring", "cloud",
    "architecture", "disaster recovery", "PostgreSQL", "Linux", "hybrid", "remote development",
    "data science", "open source", "continuous delivery", "microservices", "containers",
    "engineering", "leadership", "governance", "delivery", "support", "developer experience",
)


def valid_pdf(data):
    if len(data) > MAX_PDF or not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
        return False
    try:
        pdf = PdfReader(BytesIO(data), strict=True)
        return not pdf.is_encrypted and len(pdf.pages) > 0
    except Exception:
        return False


def tags_for(text):
    return [tag for tag in TAGS if re.search(r"(?<!\w)" + re.escape(tag) + r"s?(?!\w)", text, re.I)]


def first_person(fact):
    if fact.startswith("I "):
        return fact
    if fact.startswith("As "):
        return fact.replace(", designed ", ", I designed ", 1)
    return f"I {fact[0].lower()}{fact[1:]}"


def extract_evidence(cv):
    """Only extract achievement bullets in known sections, not skills, notes or contact info."""
    section = heading = role = dates = employer_dates = ""
    previous_continued = False
    evidence = []
    for number, line in enumerate(cv.splitlines(), 1):
        if line.startswith("## "):
            section = line[3:].strip()
            heading = role = dates = ""
        elif section not in {"Experience", "Experience (continued)", "Professional Experience",
                             "Open Source & Independent Engineering", "Projects", "Selected Projects"}:
            continue
        elif line.startswith("### "):
            heading = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", line[4:])
            role = dates = employer_dates = ""
        elif line.startswith("**") and "** | " in line:
            title, dates = line[2:].split("** | ", 1)
            role = f"{role}, {title}" if role and previous_continued else title
            dates = dates.rstrip("\\") if not previous_continued else employer_dates
        elif re.match(r"^(?:[A-Z][a-z]{2} )?\d{4} – |^Rancher Labs:", line):
            dates = line.split(" · [")[0]
            employer_dates = dates
        elif line.startswith("**Independent infrastructure lab:"):
            heading, role, dates = "Independent infrastructure lab", "", ""
            fact = line.split("**")[-1].strip()
            evidence.append({"source": heading, "line": number, "fact": fact,
                             "tags": tags_for(fact), "kind": "home lab"})
        elif heading and line.startswith("- "):
            fact = line[2:].strip()
            evidence.append({
                "source": " · ".join(filter(None, [heading, role, dates])),
                "line": number, "fact": fact, "tags": tags_for(fact),
                "kind": "project" if section.startswith("Open Source") or section.endswith("Projects") else "employment",
            })
        previous_continued = line.endswith("\\")
    return evidence


def bundle_evidence(contents):
    facts = []
    seen = set()
    for filename, label in (("cv.md", "CV"), ("resume.md", "Résumé"), ("projects.md", "Projects")):
        for item in extract_evidence(contents.get(filename, b"").decode()):
            if not item["fact"] or (filename == "projects.md" and item["kind"] != "project"):
                continue
            key = (item["source"], item["fact"])
            if key not in seen:
                facts.append({**item, "document": label})
                seen.add(key)
    return facts


def read_bundle(upload):
    if upload.size > 12 * 1024 * 1024:
        raise ValueError("Bundle exceeds 12 MiB.")
    try:
        with ZipFile(upload) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or set(names) not in (FILES | {"manifest.json"},
                                                                  FILES | {"manifest.json", "projects.md"}):
                raise ValueError
            contents = {}
            for name in names:
                limit = MAX_PDF if name.endswith(".pdf") else 256 * 1024
                with archive.open(name) as stream:
                    contents[name] = stream.read(limit + 1)
                if len(contents[name]) > limit:
                    raise ValueError
        manifest = json.loads(contents.pop("manifest.json"))
        hashes = {key: hashlib.sha256(value).hexdigest() for key, value in contents.items()}
        if manifest["sha256"] != hashes or not re.fullmatch("[0-9a-f]{40}", manifest["commit"]):
            raise ValueError
        pdfs = {key: contents[f"{key}.pdf"] for key in DOCUMENTS}
        if not all(valid_pdf(data) for data in pdfs.values()):
            raise ValueError
        sources = [contents[f"{key}.md"].decode() for key in DOCUMENTS]
        names = [re.search(r"^# (.{1,150})$", text, re.M).group(1) for text in sources]
        evidence = bundle_evidence(contents)
        if names[0] != names[1] or not evidence or len(evidence) > 200:
            raise ValueError
    except (ValueError, TypeError, AttributeError, KeyError, BadZipFile, RuntimeError, ZlibError, EOFError, OSError) as exc:
        raise ValueError("Invalid release. Rebuild it using the reviewed resume-cv commit.") from exc
    return dict(full_name=names[0], source_commit=manifest["commit"], evidence=evidence,
                checksums={key.removesuffix(".pdf"): value for key, value in hashes.items()}, **pdfs)
