"""Local review hints. Never treat a keyword match as proof of experience."""
import hashlib
import re
from itertools import islice

from .career import tags_for, valid_pdf
from .drafting import ad_text, approved_facts, match, omit_letter, requirements


LETTER = re.compile(r"\b(?:cover(?:ing)?|application) letter\b", re.I)
DOCUMENT = re.compile(r"\b(?:cv|resume|résumé|attachments?|uploads?|files?)\b", re.I)
LIMIT = re.compile(r"\b([1-9][\d,]{0,7})[- ]*(words?|characters?|chars?)\b", re.I)
SIZE = re.compile(r"\b(\d{1,4}(?:\.\d+)?)\s*(KB|MB|MiB|KiB)\b", re.I)
FIGURE = re.compile(r"(?<!\w)\d+(?:[.,]\d+)*%?(?!\w)")
SENSITIVE = re.compile(r"\b(?:confidential|under (?:an? )?nda|internal only|non[- ]public|trade secret|"
                       r"password|api key|access token|client secret)\b", re.I)
CREDENTIAL = re.compile(r"\b(?:certified|certification|bachelor(?:['’]?s)?|master(?:['’]?s)?|ph\.?d|doctorate|clearance)\b", re.I)


def evidence_map(ad, release):
    for clause in islice(dict.fromkeys(requirements(ad)), 12):
        facts = match(clause, release)
        hits = {tag.casefold() for fact in facts for tag in fact["hits"]}
        gaps = [tag for tag in tags_for(clause) if tag.casefold() not in hits]
        yield {"clause": clause, "facts": facts, "gaps": gaps}


def claim_checks(letter, release):
    evidence = "\n".join(fact["sentence"] for fact in approved_facts(release))
    figures = set(FIGURE.findall(letter)) - set(FIGURE.findall(evidence))
    if figures:
        yield "Check figures absent from approved examples: " + ", ".join(sorted(figures)) + "."
    if {m.casefold() for m in CREDENTIAL.findall(letter)} - {m.casefold() for m in CREDENTIAL.findall(evidence)}:
        yield "Check the qualification or clearance claim against your records."
    if SENSITIVE.search(letter):
        yield "Check the letter for confidential information before sharing it."


def packet_checks(draft):
    ad = draft.snapshot
    letter = draft.letter.replace("\r\n", "\n")
    words, characters = len(letter.split()), len(letter)
    pdf = draft.selected_pdf
    warnings = list(claim_checks(letter, draft.release))
    instructions = []
    blocked = False
    if not valid_pdf(pdf) or hashlib.sha256(pdf).hexdigest() != draft.checksum(draft.document):
        warnings.append("The selected PDF is unreadable or its checksum changed. Check your materials.")
        blocked = True
    if letter and omit_letter(ad):
        warnings.append("The ad asks for no cover letter. Check whether to remove it.")
    for clause in re.split(r"(?<=[.!?;])\s+|\n+", ad_text(ad)):
        if not clause:
            continue
        if re.search(r"\b(?:selection criteria|statement of claims|separate responses?)\b", clause, re.I):
            instructions.append(clause)
        if LETTER.search(clause):
            instructions.append(clause)
            for cap in LIMIT.finditer(clause):
                if (re.search(r"(?:at least|min(?:imum)?(?: of)?|no fewer than)[:\s]*$", clause[:cap.start()], re.I)
                        or re.match(r"\s*(?:minimum|or more)\b", clause[cap.end():], re.I)):
                    continue
                maximum = int(cap[1].replace(",", ""))
                count, unit = (words, "words") if cap[2].lower().startswith("word") else (characters, "characters")
                if count > maximum:
                    warnings.append(f"Letter exceeds the advertised limit of {maximum} {unit} by {count - maximum}.")
        if DOCUMENT.search(clause) and (SIZE.search(clause) or re.search(r"\b(?:docx?|pdf)\b", clause, re.I)):
            instructions.append(clause)
            if not LETTER.search(clause):
                if re.search(r"\b(?:docx?|word)\b", clause, re.I) and not re.search(r"\bpdf\b", clause, re.I):
                    warnings.append("The employer mentions a Word document. Check whether the selected PDF is accepted.")
                for size in SIZE.finditer(clause):
                    if len(pdf) > float(size[1]) * (1024 if size[2].lower().startswith("k") else 1024**2):
                        warnings.append(f"The selected PDF exceeds {size.group()}.")
    return {"warnings": list(dict.fromkeys(warnings)), "instructions": list(dict.fromkeys(instructions))[:8],
            "words": words, "characters": characters, "bytes": len(pdf), "blocked": blocked,
            "requirements": list(evidence_map(ad, draft.release))}
