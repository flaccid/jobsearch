"""Extract advertised pay verbatim, without estimating or converting currencies."""
import re

from .descriptions import readable_text


# Browser captures can include other vacancies with their own salary badges.
END_OF_AD = re.compile(
    r"^(?:set alert for similar jobs|more jobs|similar jobs|recommended jobs|jobs you may be interested in)$",
    re.I | re.M,
)
CURRENCY = r"(?:AUD|USD|NZD|CAD|GBP|EUR)"
HOURLY = r"(?:/\s*|per |an? )(?:hours?|hrs?|h)\b|p\.?h\b\.?|hourly\b"
PERIOD = (rf"{HOURLY}|(?:/\s*|per |an? )(?:day|d|week|wk|month|mo|year|yr|annum)\b|"
          r"p\.?a\b\.?|daily|weekly|monthly|yearly|annually")
AMOUNT = (
    rf"(?:(?:{CURRENCY}\s*[$£€]?|(?:US|AU|NZ|A|C)?\$|£|€)\s*)?"
    r"(?:\d{1,3}(?:,\d{3}){1,2}|\d{1,7})(?:\.\d{1,2})?(?:\s*k\b)?"
    rf"(?:\s*{CURRENCY}\b)?(?:\s*(?:{PERIOD}))?"
)
PAY = re.compile(
    rf"(?<![\w.,$])(?:(?:up to|from|starting at)\s+)?(?P<low>{AMOUNT})"
    rf"(?:\s*(?:[-–—]|to\b|and\b)\s*(?P<high>{AMOUNT}))?"
    r"(?:\s+base\b)?(?:\s*(?:\+|plus|incl\.?|including|inclusive of)\s*(?:\d+(?:\.\d+)?%\s*)?super(?:annuation)?\b)?"
    r"(?!\w|[.,]\d)", re.I,
)
MONEY = re.compile(rf"[$£€]|\b{CURRENCY}\b|\d\s*k\b", re.I)
RATE = re.compile(rf"(?:{PERIOD})|\bsuper(?:annuation)?\b", re.I)
LABEL = re.compile(r"\b(?:salary|remuneration|compensation|pay|package|day rate|hourly rate|base|wage)\b", re.I)
OTHER = re.compile(
    r"\b(?:allowance|training|referral|stipend|donations?|funding|revenue|million|billion|valuation|"
    r"grant value|sign[- ]on bonus|learning budget|home office|reimbursement|wellbeing|customers|"
    r"salary packaging|transactions|users|arr|equity grant)\b", re.I,
)


def advertised_amounts(title, text):
    for index, line in enumerate([title, *text.splitlines()]):
        for candidate in PAY.finditer(line):
            value = candidate.group()
            before = line[max(0, candidate.start() - 55):candidate.start()]
            after = line[candidate.end():candidate.end() + 35]
            labelled = LABEL.search(before)
            if not (MONEY.search(value) or labelled) or after.startswith("%"):
                continue
            if OTHER.search(before) or OTHER.search(re.split(r"[,;]|\band\b|\+", after, maxsplit=1)[0]):
                continue
            number = re.search(r"[\d,]+(?:\.\d+)?", candidate["low"]).group()
            amount = float(number.replace(",", ""))
            if re.search(r"\d\s*k\b", value, re.I):
                amount *= 1000
            if not amount or (amount < 10000 and not RATE.search(value) and not (labelled and MONEY.search(value))):
                continue
            standalone = not (before + after).strip(" •:|")
            if (labelled or candidate["high"] or RATE.search(value) or value.lower().startswith(("up to ", "from "))
                    or ((index == 0 or standalone) and re.search(r"[$£€]|AUD", value, re.I))):
                yield value


def remuneration(title, description):
    text = END_OF_AD.split(readable_text(description), maxsplit=1)[0]
    return next(advertised_amounts(title, text), None)


def hourly_pay(text):
    text = END_OF_AD.split(text, maxsplit=1)[0]
    label = re.search(r"\b(?:hourly[- ](?:rates?|pay|wages?|compensation)|paid hourly)\b", text, re.I)
    if label:
        return label.group()
    return next((value for value in advertised_amounts("", text) if re.search(HOURLY, value, re.I)), None)
