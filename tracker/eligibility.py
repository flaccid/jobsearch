"""Hiring geography and working-hour evidence, independent of job board."""
import re


AU = re.compile(
    r"\b(?:australia|au|sydney|melbourne|brisbane|canberra|adelaide|perth|hobart|darwin|"
    r"new south wales|queensland|tasmania|nsw|qld|vic|tas)\b", re.I)
REGIONAL = re.compile(r"\b(?:apac|asia[- ]pacific|anz|worldwide|global|anywhere)\b|^remote$", re.I)
AU_HIRING = re.compile(
    r"\b(?:remote(?:ly)?|work|hiring|based|located|reside|live|open to (?:candidates|applicants)) "
    r"(?:from )?(?:anywhere )?(?:in |across |within |throughout )?(?:australia|au)\b"
    r"|\b(?:australia|au)[ -]+remote\b", re.I)
FOREIGN = (r"(?:united states(?: of america)?|u\.?s\.?a?|north america|canada|united kingdom|u\.?k\.?"
           r"|europe|eu|emea|americas|new zealand|nz|singapore|india|japan|germany|ireland)")
RESTRICTION = re.compile(
    rf"\b(?:{FOREIGN}(?:[- ]based)?(?: (?:candidates|applicants|residents))?[- ]only"
    rf"|(?:must|required to|need to) (?:currently )?(?:be (?:based|located)|live|reside) "
    rf"(?:in|within) (?:the )?{FOREIGN}|(?:only (?:hire|hiring|available|open)|restricted|limited) "
    rf"(?:in|to|within) (?:the )?{FOREIGN}|(?:excluding|except|outside(?: of)?) australia"
    r"|(?:not|never) (?:currently )?(?:hiring|available|open|eligible) (?:in|from|within|to) australia"
    r"|(?:cannot|can.t|do not|don.t) (?:currently )?hire (?:in|from) australia"
    r"|australia (?:is )?(?:excluded|not eligible)|not (?:available )?(?:to|for) australian applicants)\b", re.I)
ZONE = re.compile(
    r"\b(?:(?:us|uk|european|pacific|eastern|central|mountain|london|san francisco|new york|north american)"
    r" (?:business |working |office |core )?(?:hours|time(?: ?zone)?)|(?:utc|gmt)(?:\s*[+−-]\s*\d{1,2}(?::\d\d)?)?"
    r"|pst|pdt|est|edt|cst|cdt|cet|cest|bst|ist|aest|aedt|awst|acst|[a-z]+ time zones?)\b", re.I)
HOURS = re.compile(
    r"\b(?:overlap|working hours|core hours|business hours|office hours|work (?:in|on|during|between|[0-9])"
    r"|must|require[ds]?|expected to|available (?:from|between|during)|within \d+ hours?|\d+\s*(?:am|pm)"
    r"|time ?zone(?=\s*[:\-])|only|between (?:utc|gmt))\b", re.I)
OPTIONAL = re.compile(r"\b(?:no (?:required |mandatory )?overlap|(?:overlap|hours) (?:is |are )?(?:optional|not required))\b", re.I)


def location_review(location, text):
    """Return review prompts, not decisions about the applicant's availability."""
    checks = []
    restriction = RESTRICTION.search(f"{location}\n{text}")
    if restriction:
        checks.append(f"Check Australian hiring eligibility: “{restriction.group()}”.")
    elif not AU.search(location) and (not AU_HIRING.search(text) or (location and not REGIONAL.search(location))):
        checks.append(f"Location “{location or 'not supplied'}” does not confirm hiring from Australia.")
    for clause in re.split(r"(?<=[.!?;])\s+|\n+", f"{location}\n{text}"):
        zone = ZONE.search(clause)
        if not zone or OPTIONAL.search(clause):
            continue
        if HOURS.search(clause) or zone.group().lower().endswith("hours"):
            start = max(0, zone.start() - 90)
            quote = clause[start:zone.end() + 70].strip()
            checks.append(f"Confirm the required hours from Australia: “{quote}”.")
            break
    return checks
