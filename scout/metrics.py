"""Every number in the brief. Pure functions: no model, no network, no clock.

The rules are listed in docs/SPEC.md sections 5 and 6.
"""

import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from scout.skills_aliases import ALIASES, SOFT_SKILLS

ENOUGH = 30  # relevant postings that stop the broadening, and the High-confidence bar
MEDIUM_FROM = 10
MIN_SAMPLE = 5  # for a pay band, and for a city to speak for itself
MIN_FOR_OUTLIERS = 8
LEVELS = ["Low", "Medium", "High"]


# --- confidence and area ---------------------------------------------------------------------


def confidence(n: int, drops: int = 0) -> str:
    """High, Medium or Low from the sample size, lowered once for each reason to doubt it."""
    level = 2 if n >= ENOUGH else 1 if n >= MEDIUM_FROM else 0
    return LEVELS[max(level - drops, 0)]


def area_scope(in_city: int, in_all: int) -> str:
    """Which postings to compute from: the 'city', the 'wider' area, or too 'thin' for either."""
    if in_city >= MIN_SAMPLE:
        return "city"
    return "wider" if in_all >= MIN_SAMPLE else "thin"


# --- pay -------------------------------------------------------------------------------------

PAY_WORDS = re.compile(
    r"\b(?:salary|salaries|ctc|stipend|pay|compensation)\b|₹|\b(?:rs|inr)(?![a-z])"
)
LPA = re.compile(r"(?<![a-z])lpa(?![a-z])")
ANNUAL = re.compile(
    r"\bper annum\b|(?<![a-z])p\.\s?a(?![a-z])|\ba year\b|\bper year\b|\bannually\b|\byearly\b"
)
MONTHLY = re.compile(
    r"\bper month\b|/\s?month\b|(?<![a-z])p\.\s?m(?![a-z])|\ba month\b|\bmonthly\b"
)
LAKH = re.compile(r"(?<![a-z])(?:lakhs?|lacs?|lpa)(?![a-z])")
# A full stop only ends a sentence before a capital, so "p.a." and "₹1.5" stay whole.
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z₹])|[\n;|•]+")
NOT_STATED = {"no salary", "predicted by the API"}  # every other failure is "unreadable"


def pay_cues(text: str) -> tuple[set[str], bool]:
    """The pay periods the text states, and whether it talks in lakhs.

    A cue only counts in a sentence about pay, so "5 lakh records per month" is ignored.
    """
    periods: set[str] = set()
    lakhs = False
    for raw in SENTENCE_END.split(text):
        sentence = raw.lower()
        lpa = bool(LPA.search(sentence))
        if not (lpa or PAY_WORDS.search(sentence)):
            continue
        if lpa or ANNUAL.search(sentence):
            periods.add("annual")
        if MONTHLY.search(sentence):
            periods.add("monthly")
        lakhs = lakhs or bool(LAKH.search(sentence))
    return periods, lakhs


def _inr_band(value: float) -> str:
    """With no cue, the size of an Indian salary says what period it must be."""
    if value < 10_000:
        return "unusable"
    if value < 100_000:
        return "monthly"
    if value < 200_000:
        return "ambiguous"
    return "annual"


def annual_pay(posting: dict, country: str) -> tuple[float | None, str]:
    """(yearly figure, rule used), or (None, why there is no usable figure)."""
    if posting["salary_is_predicted"]:
        return None, "predicted by the API"
    values = [v for v in (posting["salary_min"], posting["salary_max"]) if v]
    if not values:
        return None, "no salary"

    if country != "in":  # US and GB adverts quote either an hourly or a yearly figure
        hourly = {v < 200 for v in values}
        if len(hourly) > 1:
            return None, "min and max disagree"
        period, rule = ("hourly", "hourly") if hourly.pop() else ("annual", "annual")
    else:
        periods, lakhs = pay_cues(f"{posting['title']}\n{posting['description']}")
        if len(periods) > 1:
            return None, "conflicting periods"
        if periods:
            period = periods.pop()
            rule = f"cue: {period}"
            if lakhs:
                values = [v * 100_000 if v < 100 else v for v in values]
            if min(values) < 1_000:
                return None, "unusable"
        else:
            bands = {_inr_band(v) for v in values}
            if len(bands) > 1:
                return None, "min and max disagree"
            period = bands.pop()
            if period in ("unusable", "ambiguous"):
                return None, period
            rule = f"band: {period}"

    factor = {"annual": 1, "monthly": 12, "hourly": 2080}[period]
    return factor * sum(values) / len(values), rule


def pay_summary(figures: list[tuple[str, float]]) -> dict:
    """Quartiles of (posting id, yearly figure) pairs; too few figures are left as a list."""
    kept = figures
    if len(figures) >= MIN_FOR_OUTLIERS:
        q1, _, q3 = statistics.quantiles([v for _, v in figures], n=4, method="inclusive")
        reach = 1.5 * (q3 - q1)
        kept = [(i, v) for i, v in figures if q1 - reach <= v <= q3 + reach]
    p25 = median = p75 = None
    if len(kept) >= MIN_SAMPLE:
        p25, median, p75 = statistics.quantiles([v for _, v in kept], n=4, method="inclusive")
    return {
        "n": len(kept),
        "figures": kept,
        "p25": p25,
        "median": median,
        "p75": p75,
        "outliers_removed": len(figures) - len(kept),
    }


# --- skills ----------------------------------------------------------------------------------

_CANONICAL = {
    spelling.lower(): name for name, others in ALIASES.items() for spelling in [name, *others]
}


def canonical_skill(skill: str) -> str:
    """One name per skill, so "PowerBI" and "Power BI" are counted together."""
    cleaned = " ".join(skill.split())
    return _CANONICAL.get(cleaned.lower(), cleaned)


def mentions(spelling: str, text: str) -> bool:
    """True if the text says this spelling as a word of its own."""
    word = re.escape(spelling)
    if len(spelling) > 2:
        return bool(re.search(rf"(?<![A-Za-z0-9+#]){word}(?![A-Za-z0-9+#])", text, re.IGNORECASE))
    # One and two letters are everywhere: the case must match and nothing may be glued on,
    # which rules out "R&D", "Q & R", "R-squared", "C++" for C and initials such as "R.K.".
    pattern = (
        rf"(?<![A-Za-z0-9+#&'’\-])(?<!\b[A-Z] & ){word}"
        rf"(?![A-Za-z0-9+#&'’\-])(?!\s*&\s*[A-Z]\b)(?!\.[A-Za-z])"
    )
    return bool(re.search(pattern, text))


def _says(posting: dict, spellings: list[str]) -> bool:
    text = f"{posting['title']}\n{posting['description']}"
    return any(mentions(spelling, text) for spelling in spellings)


def verify_skills(claimed: list[str], posting: dict) -> tuple[list[str], list[str]]:
    """(kept, rejected): a skill the model claims counts only if the advert's own text says it."""
    kept: list[str] = []
    rejected: list[str] = []
    seen: set[str] = set()
    for claim in claimed:
        name = canonical_skill(claim)
        if not name or name.lower() in seen or name.lower() in SOFT_SKILLS:
            continue
        seen.add(name.lower())
        spellings = [claim.strip(), name, *ALIASES.get(name, [])]
        (kept if _says(posting, spellings) else rejected).append(name)
    return kept, rejected


def keyword_skills(posting: dict) -> list[str]:
    """Last resort when no model can read the advert: look for the skills we already know."""
    return [name for name, others in ALIASES.items() if _says(posting, [name, *others])]


def top_skills(
    skills_by_id: dict[str, list[str]], limit: int = 5, at_least: int = 2
) -> list[tuple[str, list[str]]]:
    """(skill, ids of the postings naming it), most named first."""
    ids: dict[str, list[str]] = defaultdict(list)
    names: dict[str, str] = {}
    for posting_id, skills in skills_by_id.items():
        for key, name in {skill.lower(): skill for skill in skills}.items():
            ids[key].append(posting_id)
            names.setdefault(key, name)
    ranked = sorted(ids, key=lambda key: (-len(ids[key]), key))
    return [(names[key], ids[key]) for key in ranked if len(ids[key]) >= at_least][:limit]


# --- employers and recency -------------------------------------------------------------------

COMPANY_SUFFIX = re.compile(r"\s+(?:private limited|pvt|ltd|limited|inc|llp|technologies)$")


def employer_key(company: str) -> str:
    """Treat "Acme Technologies Pvt. Ltd." and "acme" as one employer."""
    key = " ".join(re.sub(r"[^\w&+]", " ", company.lower()).split())
    while (shorter := COMPANY_SUFFIX.sub("", key)) != key:
        key = shorter
    return key


def top_employers(postings: list[dict], limit: int = 5) -> list[tuple[str, list[str]]]:
    """(name, posting ids) of the biggest advertisers, using each one's commonest spelling."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for posting in postings:
        if posting["company"]:
            groups[employer_key(posting["company"])].append(posting)
    ranked = sorted(groups.items(), key=lambda group: (-len(group[1]), group[0]))[:limit]
    return [
        (Counter(p["company"] for p in group).most_common(1)[0][0], [p["id"] for p in group])
        for _, group in ranked
    ]


def recent_ids(postings: list[dict], as_of: str, days: int) -> list[str]:
    """Postings dated within `days` of the day the data was captured, counted in whole days."""
    cutoff = datetime.fromisoformat(as_of).date() - timedelta(days=days)
    return [
        p["id"]
        for p in postings
        if p["created"] and datetime.fromisoformat(p["created"]).date() >= cutoff
    ]


# --- hiring outlook --------------------------------------------------------------------------


def senior_share(levels: list[str]) -> float | None:
    """Share of senior roles among those stating a level; None if under half state one."""
    stated = [level for level in levels if level != "unstated"]
    if not stated or len(stated) * 2 < len(levels):
        return None
    return stated.count("senior") / len(stated)


def hiring_outlook(
    headline: int | None,
    relevant: int,
    recent_share: float,
    top5_share: float | None,
    senior: float | None,
    drops: int = 0,
) -> dict:
    """How hard hiring looks from demand alone; the API cannot show how many candidates exist."""
    if relevant == 0:
        return {
            "label": "Competitive",
            "confidence": "Low",
            "points": None,
            "breakdown": {},
            "note": "no postings retrieved; outlook not assessable",
        }
    breakdown = {
        "headline": 0 if headline is None else 2 if headline >= 500 else int(headline >= 100),
        "recent": int(recent_share >= 0.40),  # many new adverts: employers are hiring now
        "top5": int(top5_share is not None and top5_share < 0.25),  # many employers competing
        "senior": int(senior is not None and senior >= 0.40),  # senior people are harder to find
    }
    points = sum(breakdown.values())
    label = "Favourable" if points <= 1 else "Competitive" if points <= 3 else "Hard to fill"

    level, note = confidence(relevant, drops), ""
    if headline is None:
        level, note = "Low", "the total match count was unavailable"
    elif relevant < MEDIUM_FROM:
        level, note = "Low", "the data is thin"
    return {
        "label": label,
        "confidence": level,
        "points": points,
        "breakdown": breakdown,
        "note": note,
    }
