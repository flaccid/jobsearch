"""JobSpy request parameters shared by the importer and the settings page."""

import re
from urllib.parse import urlencode

from .eligibility import location_review
from .remuneration import END_OF_AD, hourly_pay

PROVIDERS = {"seek": "SEEK", "linkedin": "LinkedIn"}
QUERIES = ("DevOps Engineer", "Platform Engineer", "Cloud Engineer", "Forward Deployed Engineer",
           "Product Engineer", "AI Engineer", "Integration Engineer", "Systems Engineer")
DEFAULT_LIMIT = 80
SEARCH_DAYS = 3
LOOKBACK_DAYS = 60


def linkedin_searches():
    return {term: "https://www.linkedin.com/jobs/search/?" + urlencode(
        {"keywords": term, "location": "Australia", "f_WT": "2", "sortBy": "DD"})
        for term in QUERIES}


FULL_TIME = re.compile(r"\bfull[- _‑–]?time\b", re.I)

EXCLUDED_ROLE = re.compile(r"\b(?:sre[s]?|site[- ]reliability|support)\b", re.I)
MLOPS_TITLE = re.compile(r"\b(?:ml[- ]?ops|machine learning operations)\b", re.I)
PIPELINE = r"(?:ml|machine learning|model training|model retraining) pipelines?"
ML_PIPELINES = re.compile(
    rf"\b(?:operat(?:es?|ing)|manag(?:es?|ing)|run(?:s|ning)?|(?:maintain|monitor|own|build)(?:s|ing)?)"
    rf"\b[^.\n]{{0,45}}\b{PIPELINE}\b", re.I)
INFRA_WORK = re.compile(
    r"\b(?:(?:build|design|develop|own|implement|provision|architect|lead|maintain)(?:s|ing)?"
    r"|(?:scal|operat|manag)(?:es?|ing))\b"
    rf"(?:(?!\b{PIPELINE}\b)[^.\n]){{0,70}}?\b(?:cloud infrastructure|cloud provisioning|developer platforms?|"
    r"(?:ai|llm|inference|gpu|compute|kubernetes|cloud|ml) (?:platforms?|infrastructure|clusters?)|"
    r"kubernetes|terraform|infrastructure as code|internal developer tools?)\b", re.I)
ENGINEERING_DUTIES = re.compile(
    r"\b(?:cloud provisioning|provisioning services|platform engineer(?:ing)?|developer platform|customer-facing APIs?"
    r"|APIs? and services[^.\n]{0,100}\bprovision(?:ing|ed)? connectivity|AI deployment|cloud compute infrastructure)\b", re.I)
TECHNICAL_LEAD = re.compile(r"\b(?:architect|technical lead|tech lead|engineering (?:lead|manager)|head of engineering)\b", re.I)
FACING = r"(?:client|customer)[- ‑]facing"
CONSULTING_TITLE = re.compile(rf"\b(?:consultant|consulting|{FACING}(?! (?:APIs?|software|products?|applications?|features?)\b))\b", re.I)
CLIENT_WORK = re.compile(
    rf"\b(?:consulting (?:engagements?|roles?|positions?|projects?|services|assignments?|duties)"
    rf"|(?:as|be) (?:an? )?(?:technical |cloud |senior )*consultant"
    rf"|{FACING}(?: (?:roles?|positions?|work|responsibilities|duties|engagements?|engineers?|meetings?)\b|(?=[.,;:!\n]|$))"
    r"|(?:(?:work|partner|interact|consult)(?:ing)?|(?:collaborat|engag|liais|interfac)(?:e|ing)) (?:directly |closely )?with"
    r" (?:our |external |enterprise |end )?(?:clients|customers)"
    r"|(?:advise|coach|train|meet|present to|embed(?:ded)? (?:with|within)) "
    r"(?:(?:our|a|an|the|external|enterprise) )?(?:clients|customers|(?:client|customer) (?:staff|teams?|stakeholders?))"
    r"|(?:lead|run|facilitate|conduct) (?:client|customer) (?:workshops?|meetings?|demos?|discovery sessions?))\b", re.I)
NEGATED = re.compile(r"\b(?:non[- ]|never |no |not (?:an? )?|(?:do not|don't|won't) (?:be )?)$", re.I)
NON_PERMANENT = re.compile(
    r"\b(?:fixed[- ]term|contract[- ]to[- ](?:hire|perm)|(?:contract|temporary|temp|casual|freelance|interim)"
    r"\s+(?:role|position|opportunity|basis|engagement)|\d+[- ]months?['’ ]*(?:contract|assignment|engagement)"
    r"|day rate|daily rate|parental leave cover|possibility of permanency|contract with"
    r"|(?:type|engagement)\s*:\s*(?:contract|temp)|(?:not|non)[- ]permanent)\b", re.I)
PERMANENT = re.compile(
    r"\b(?:permanent(?:ly)?\s+(?:full[- ]time|part[- ]time|role|position|employment|opportunity|employee|basis|job|hire)"
    r"|(?:position|role|employment type|job type|employment status)\s*[:–-]\s*permanent"
    r"|(?:full|part)[- ]time[, /-]+permanent|ongoing employment|indefinite (?:employment|term))\b", re.I)
OFFICE = re.compile(
    r"\b(?:hybrid (?:work(?:ing)?|model|role|arrangement|schedule|environment|basis)|not (?:a )?(?:fully )?remote|no remote work"
    r"|(?:on[- ]?site|office[- ]based) (?:role|position|work arrangement)|(?:days?|times?) (?:per |a |each )?"
    r"(?:week )?(?:in|at|from) (?:our |the |an )?office|days? (?:a |per |each )?week on[- ]?site"
    r"|(?:required|mandatory) (?:office attendance|on[- ]?site)|must (?:attend|work (?:in|from)) (?:our |the )?office"
    r"|in[- ]office attendance|remote (?:after|until) probation)\b", re.I)
FULLY_REMOTE = re.compile(
    r"\b(?:fully[- ]remote|100%\s*remote|remote[- ]only|work (?:remotely )?from anywhere"
    r"|remote (?:anywhere )?(?:in|within|across|throughout|from) australia|entirely remote"
    r"|regularly work from home rather than (?:a |an |the )?[\w -]*office)\b", re.I)
REMOTE_BADGE = re.compile(r"^LinkedIn workplace: remote \(Fully remote\)\.?\s*$", re.I | re.M)
OPTIONAL_OFFICE = re.compile(
    r"\b(?:one|two|three|\d)(?: or (?:two|three|\d))? days? (?:a|per) week in the office"
    r",?\s+or\s+(?=fully remote (?:anywhere )?(?:in|within|across) australia\b)", re.I)

# Require both national hiring and an attendance clause explicitly limited to
# people near a hub. A national footprint or a hybrid badge alone is not enough.
NATIONAL_HIRING = re.compile(
    r"\b(?:available|open) to (?:candidates|applicants) (?:across|throughout|anywhere in) australia\b"
    r"|\bremote (?:across|within|throughout) australia\b", re.I)
LOCAL_ATTENDANCE = re.compile(
    r"\bif you (?:are|live) (?:local to|near|close to) (?:one of )?(?:(?:our|the|a) )?"
    r"(?:[\w-]+ ){0,3}(?:hubs?|offices?)\b[, ]+(?:you (?:will be expected to|must|are expected to) )?"
    r"(?:be in (?:the )?office|attend (?:the )?office|work (?:in the office|hybrid))\b", re.I)
LOCAL_BENEFIT = re.compile(
    r"\bhybrid work(?:ing)? (?:environment|arrangement|model),?\s+with (?:an? )?expectation for local "
    r"[\w-]+ to be in (?:the )?office\b", re.I)


def title_matches(title, pattern):
    return not EXCLUDED_ROLE.search(title) and not MLOPS_TITLE.search(title) and bool(pattern.search(title))


def role_issue(title, description, pattern, company=""):
    """Apply the same role preferences to discovery, manual review and ranking."""
    excluded = EXCLUDED_ROLE.search(title)
    if excluded:
        return "Excluded role", f"The title contains “{excluded.group()}”. You exclude support and site reliability roles."
    duties = role_employment_text(END_OF_AD.split(description, maxsplit=1)[0], company)
    infrastructure = INFRA_WORK.search(duties)
    pipelines = MLOPS_TITLE.search(title) or ML_PIPELINES.search(duties)
    if pipelines and not infrastructure:
        return "MLOps", f"“{pipelines.group()}” indicates ML operations without clear platform-building duties."
    if pattern.search(title) or (MLOPS_TITLE.search(title) and infrastructure):
        return None
    if TECHNICAL_LEAD.search(title) and infrastructure:
        return None
    if not re.search(r"\bengineer\b", title, re.I):
        return "Role family", f"“{title}” is outside the target role families without matching technical leadership duties."
    if not infrastructure and not ENGINEERING_DUTIES.search(duties):
        return "Engineering duties", f"“{title}” is outside the target title patterns, and no relevant engineering duties were found."


COMPANY_SECTION = re.compile(r"^(?:about (?:us|(?:the |our )?company|the employer)|who we are|company (?:profile|overview))\s*(?:$|[:–—])", re.I)
ROLE_SECTION = re.compile(
    r"^(?:(?:about )?(?:the |this )?(?:role|job|position|opportunity)|(?:job |position )?(?:details|description|summary)"
    r"|(?:key )?responsibilities|requirements|qualifications|what you.ll do|what we offer|benefits|employment type)"
    r"\s*(?:$|[:–—])", re.I)
ROLE_STATEMENT = re.compile(r"\b(?:this (?:role|job|position|opportunity) (?:is|will be)|employment type\s*:)", re.I)
STAFFING_SERVICE = re.compile(
    r"\bcontract[- ]to[- ]hire\s+(?:(?:staffing|recruitment|recruiting|placement)\s+)?(?:services|solutions)\b", re.I)


def role_employment_text(description, company):
    """Keep employer marketing copy out of both positive and negative tenure evidence."""
    in_profile = False
    lines = []
    company_heading = f"about {company}".casefold() if company else None
    for line in description.splitlines():
        heading = line.strip().strip("#* ").rstrip().casefold()
        if COMPANY_SECTION.match(heading) or heading.partition(":")[0].strip() == company_heading:
            in_profile = True
        elif ROLE_SECTION.match(heading):
            in_profile = False
        if not in_profile:
            lines.append(line)
        else:
            # Even an unheaded sentence after a company bio can state the terms
            # of this particular vacancy. Do not include neighbouring sentences.
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                statement = ROLE_STATEMENT.search(sentence)
                if statement:
                    lines.append(sentence[statement.start():])
    return STAFFING_SERVICE.sub("", "\n".join(lines))


def employment_check(title, job_type, text, interval=""):
    rate = interval if interval.lower() in ("hour", "hourly") else hourly_pay(text)
    if rate:
        return "filtered_employment", f"“{rate}” indicates hourly pay, which is excluded."
    if re.search(r"contract|temp|intern|casual|freelance|fixed[-_ ]term|seasonal|non[-_ ]permanent", job_type, re.I):
        return "filtered_employment", f"The employment type is “{job_type}”, not permanent."
    excluded = (re.search(r"\b(contract(?:or)?|temp(?:orary)?|freelance|casual|internship)\b", title, re.I)
                or NON_PERMANENT.search(text)
                or re.search(r"\bfull[- _‑–]?time[, /-]+(?:contract(?:or)?|temp(?:orary)?|freelance|casual)\b", text, re.I))
    if excluded:
        return "filtered_employment", f"“{excluded.group()}” indicates non-permanent employment."
    permanent = PERMANENT.search(text) or re.search(r"\bperm(?:anent)?\b", title, re.I) or re.search(r"\bpermanent\b", job_type, re.I)
    if permanent:
        return None, ""
    if FULL_TIME.search(job_type) or FULL_TIME.search(text):
        return "full_time", "Advertised as full-time: likely permanent, but confirm the employment term."
    prefix = f"The employment type is “{job_type}”. " if job_type else ""
    return "tenure_check", prefix + "The posting does not confirm permanent employment."


def remote_check(provider, row, description):
    title = row["title"]
    location = row.get("location") or ""
    text = f"{title}\n{location}\n{description}"
    local = LOCAL_ATTENDANCE.search(text)
    if local and NATIONAL_HIRING.search(text):
        remaining = LOCAL_BENEFIT.sub("", LOCAL_ATTENDANCE.sub("", text))
        # A summary badge is less specific than the employer's local-only rule.
        remaining = re.sub(r"(?im)^LinkedIn workplace: hybrid \(Hybrid work arrangement\)\.\s*$", "", remaining)
        remaining = remaining.replace("\nWorkplace label: Hybrid work arrangement.", "")
        if not OFFICE.search(remaining) and not re.search(r"\b(?:on[- ]?site|office[- ]based)\b", f"{title} {location}", re.I):
            return "remote_check", f"Open across Australia. Office attendance is conditional: “{local.group()}”. Confirm you are outside the hub area."
    conditional = re.search(r"\b(?:Australia(?:n)? remote (?:work )?(?:considered|possible)|remote (?:work )?considered (?:in|within|across) Australia)\b", text, re.I)
    if conditional and not re.search(r"\b(?:not|never|no)\s+(?:available\s+)?(?:for\s+)?Australia(?:n)? remote", text, re.I):
        # Conditional hybrid language is expected here. Keep explicit attendance
        # requirements, negation and office-based titles as disqualifiers.
        office_text = re.sub(r"\bhybrid working\b", "", text, flags=re.I)
        if not OFFICE.search(office_text) and not re.search(r"\b(?:on[- ]?site|office[- ]based)\b", f"{title} {location}", re.I):
            return "remote_check", f"“{conditional.group()}” is conditional; fully remote work needs confirmation."
    office = OFFICE.search(text) or re.search(r"\b(?:hybrid|on[- ]?site|office[- ]based)\b", f"{title} {location}", re.I)
    if office:
        return "filtered_remote", f"“{office.group()}” conflicts with your fully remote requirement."
    # SEEK's flag is a structured work arrangement. LinkedIn derives its flag
    # from keywords, so require explicit wording in the posting instead.
    board_remote = (provider == "seek" and row.get("is_remote") is True) or row.get("remote")
    labelled_remote = re.search(r"\bremote\b", location, re.I)
    regional_remote = re.search(r"\b(?:apac remote|remote (?:in |across )?apac)\b", text, re.I)
    if not FULLY_REMOTE.search(REMOTE_BADGE.sub("", f"{title}\n{description}")):
        if regional_remote:
            return "remote_check", f"“{regional_remote.group()}” does not establish fully remote work from Australia."
        if board_remote or labelled_remote or REMOTE_BADGE.search(text):
            return "remote_check", "Only a workplace label indicates remote work. Confirm fully remote work from Australia."
        if provider == "saved":
            return "remote_check", "The saved text does not confirm a fully remote arrangement."
        return "filtered_remote", "No fully remote work arrangement was identified in the posting."
    return None, ""


def client_work(title, duties):
    for text, pattern in ((title, CONSULTING_TITLE), (duties, CLIENT_WORK)):
        for match in pattern.finditer(text):
            if not NEGATED.search(text[max(0, match.start() - 20):match.start()]):
                return match.group()


def work_checks(provider, row, description):
    title = row["title"]
    location = row.get("location") or ""
    description = END_OF_AD.split(description, maxsplit=1)[0]
    duties = role_employment_text(description, row.get("company"))
    role_text = title + "\n" + duties
    employment = employment_check(title, str(row.get("job_type", "")), role_text, str(row.get("interval", "")))
    remote, reason = remote_check(provider, row, OPTIONAL_OFFICE.sub("", description))
    checks = location_review(location, role_text)
    if checks:
        remote = remote or "remote_check"
        reason = " ".join(filter(None, [reason, *checks]))
    return employment, (remote, reason), client_work(title, duties)


def work_filter(provider, row, description, *, allow_unknown_tenure=False):
    (employment, _), (remote, _), client_duty = work_checks(provider, row, description)
    if client_duty:
        return "filtered_client_work"
    if employment == "filtered_employment" or (employment == "tenure_check" and not allow_unknown_tenure):
        return "filtered_employment"
    return remote or ("tenure_check" if employment == "full_time" else employment)


def searches(provider, query=None, limit=DEFAULT_LIMIT):
    queries = (query,) if query else QUERIES
    per_query, extra = divmod(limit, len(queries))
    for index, term in enumerate(queries):
        size = per_query + int(index < extra)
        if size:
            yield search_parameters(provider, term, size)


def search_parameters(provider, query, limit):
    seek = provider == "seek"
    if not seek and "remote" not in query.lower():
        query = f"{query} remote"
    return {
        "site_name": [provider],
        "search_term": query,
        "location": "Australia",
        "country_indeed": "Australia",
        "is_remote": seek,
        "results_wanted": limit,
        "hours_old": 24 * SEARCH_DAYS,
        "fetch_description": False,  # SEEK rejects batched details; the importer fetches one ad at a time.
        "description_format": "html",
    }
