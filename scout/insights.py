"""Turn the postings into the brief's numbers, sentences and recommendations.

Python writes every sentence here, so each number traces to the posting IDs beside it.
"""

from collections import Counter
from collections.abc import Callable

from scout import currency, metrics, relevance
from scout.relevance import in_area
from scout.schemas import Insight, Recommendations, SalaryBand

NOT_ENOUGH_PAY = "not enough disclosed pay to recommend a band"
MAX_ROUNDS = 3
SMALL_WORDS = {"and", "for", "in", "of", "the"}  # stay lowercase inside a title


def percent(part: int, whole: int) -> int:
    return round(100 * part / whole) if whole else 0


def _insight(dimension: str, text: str, area: str, level: str, ids: list[str]) -> dict:
    return Insight(
        dimension=dimension,
        text=text,
        area=area,
        confidence=level,
        n_postings=len(ids),
        evidence_ids=ids,
    ).model_dump()


class Areas:
    """The postings from the place asked for, and all of them, each set with the area it covers.

    A posting is from the place asked for if the search for that place returned it, whatever town
    the advert names. One found by a wider search counts only if its own location says so.
    """

    def __init__(self, postings: list[dict], requested: str, plan: dict):
        country = plan["country"].lower()
        country_name = relevance.COUNTRY_NAMES.get(country, country.upper())
        self.name = requested or country_name
        # What the first search covered: a radius around a city, or the place as named.
        radius = plan["radius_km"] if requested else 0
        self.searched = f"within {radius} km of {requested}" if radius else self.name
        self.everyone = postings
        self.inside = [
            p
            for p in postings
            if p["original_area"] or relevance.location_class(p, requested) == "city"
        ]
        outside = [p for p in postings if p not in self.inside]  # all from wider searches
        self.unclear = sum(relevance.location_class(p, requested) == "unclear" for p in outside)
        self.widened = bool(outside)
        # Named by the search that found them: a planned search that never ran names nothing.
        self.wider = outside[-1]["search_area"] if outside else self.searched

    def pick(self, count: Callable[[list[dict]], int]) -> tuple[str, list[dict], int]:
        """(area name, postings to compute over, confidence levels to drop)."""
        enough_here = metrics.area_scope(count(self.inside), count(self.everyone)) == "city"
        if enough_here or not self.widened:
            return self.searched, self.inside, 0
        return self.wider, self.everyone, 1


def demand(areas: Areas, headline: int | None, counts: list[dict], title: str, drops: int) -> dict:
    postings = areas.everyone
    if headline is None:
        text = f"Adzuna's total for '{title}' {in_area(areas.searched)} was not retrieved."
    else:
        text = (
            f"Adzuna counts {headline:,} postings for the title '{title}' "
            f"{in_area(areas.searched)} "
            "from the last 30 days."
        )
    text += f" This brief analysed {len(postings)} relevant postings"
    if areas.widened:
        text += f", {len(areas.inside)} of them {in_area(areas.searched)}"
    text += "."
    # The count is for the place asked for, but the evidence is every posting analysed.
    area = areas.searched
    if areas.widened:
        area, drops = areas.wider, drops + 1
    # Only first-round counts are comparable: same place, 30 days, nothing filtered.
    bigger = [
        c
        for c in counts
        if headline and c["max_days_old"] == 30 and not c["filtered"] and c["count"] >= 2 * headline
    ]
    if bigger:
        top = max(bigger, key=lambda c: c["count"])
        text += (
            f" '{top['title']}' counts {top['count']:,}, so demand may be understated "
            "under the main title."
        )
    ids = [p["id"] for p in postings]
    return _insight("demand", text, area, metrics.confidence(len(ids), drops), ids)


def pay(
    areas: Areas,
    figures: dict[str, float],
    levels: dict[str, str],
    code: str,
    drops: int,
    asked_level: str | None = None,
) -> tuple[dict, SalaryBand, int]:
    """(insight, recommended band, outliers removed)."""
    area, base, wider = areas.pick(lambda ps: sum(p["id"] in figures for p in ps))
    summary = metrics.pay_summary([(p["id"], figures[p["id"]]) for p in base if p["id"] in figures])
    ids = [posting_id for posting_id, _ in summary["figures"]]
    band = SalaryBand(area=area, p25=summary["p25"], p75=summary["p75"], text="")

    if summary["median"] is not None:
        low, mid, high = (currency.money(summary[k], code) for k in ("p25", "median", "p75"))
        text = (
            f"Disclosed pay {in_area(area)}: median {mid} a year, middle half {low} to {high}, "
            f"from {len(ids)} of {len(base)} postings."
        )
        band.text = f"{low} to {high} a year"
    elif ids:
        amounts = ", ".join(currency.money(value, code) for _, value in summary["figures"])
        text = (
            f"Only {len(ids)} of {len(base)} postings {in_area(area)} disclose pay ({amounts}), "
            "which is not enough for a band."
        )
        listed = "; ".join(
            f"{currency.money(v, code)} (posting {i})" for i, v in summary["figures"]
        )
        band.text = f"{NOT_ENOUGH_PAY}: {listed}"
    else:
        text = f"No posting {in_area(area)} disclosed pay."
        band.text = f"{NOT_ENOUGH_PAY}: no posting disclosed pay"

    if ids:
        mix = Counter(levels.get(posting_id, "unstated") for posting_id in ids)
        text += " Levels among them: " + ", ".join(f"{n} {k}" for k, n in sorted(mix.items()))
        # The level asked for is reported here and nowhere else: it never narrows the search.
        text += f" ({asked_level} was asked for)." if asked_level else "."
    if wider:
        local = [currency.money(figures[p["id"]], code) for p in areas.inside if p["id"] in figures]
        place = in_area(areas.searched)
        text += f" {place[0].upper()}{place[1:]}: {', '.join(local) or 'no disclosed pay'}."
    level = metrics.confidence(len(ids), drops + wider)
    return _insight("pay", text, area, level, ids), band, summary["outliers_removed"]


def skills(
    areas: Areas, named: dict[str, list[str]], by_keyword: set[str], drops: int
) -> tuple[dict, list[str]]:
    """(insight, top skill names)."""
    area, base, wider = areas.pick(lambda ps: sum(bool(named.get(p["id"])) for p in ps))
    by_id = {p["id"]: named.get(p["id"], []) for p in base}
    top = metrics.top_skills(by_id)
    ids = [posting_id for posting_id, found in by_id.items() if found]
    if top:
        listed = ", ".join(
            f"{name} (named in at least {len(who)} of {len(base)})" for name, who in top
        )
        text = (
            f"Skills named most {in_area(area)}: {listed}. "
            "Adzuna cuts descriptions short, so real shares are likely higher."
        )
    else:
        text = f"No skill was named in two or more postings {in_area(area)}."
    # One level down for truncated snippets; keyword matching is never better than Low.
    level = "Low" if by_keyword & set(ids) else metrics.confidence(len(ids), drops + wider + 1)
    return _insight("skills", text, area, level, ids), [name for name, _ in top]


def employers(areas: Areas, drops: int) -> tuple[dict, float | None]:
    """(insight, share of postings held by the top five)."""
    area, base, wider = areas.pick(len)
    top = metrics.top_employers(base)
    held = sum(len(ids) for _, ids in top)
    if top:
        listed = ", ".join(f"{name} ({len(ids)})" for name, ids in top)
        text = (
            f"Largest advertisers {in_area(area)}: {listed}. Together they hold "
            f"{percent(held, len(base))}% of {len(base)} postings."
        )
    else:
        text = f"No posting {in_area(area)} named an employer."
    level = metrics.confidence(len(base), drops + wider)
    share = held / len(base) if top else None
    return _insight("employers", text, area, level, [p["id"] for p in base]), share


def recency(areas: Areas, captured_at: str, long_window: bool, drops: int) -> tuple[dict, float]:
    """(insight, share posted in the last 7 days)."""
    area, base, wider = areas.pick(len)
    week = len(metrics.recent_ids(base, captured_at, 7))
    text = (
        f"{percent(week, len(base))}% of {len(base)} postings {in_area(area)} are dated "
        f"within 7 days of {captured_at[:10]}, when the data was captured."
    )
    if long_window:
        month = len(metrics.recent_ids(base, captured_at, 30))
        text += (
            f" {percent(month, len(base))}% are within 30 days; "
            "the search window was widened to 90 days."
        )
    level = metrics.confidence(len(base), drops + wider)
    return _insight("recency", text, area, level, [p["id"] for p in base]), week / len(base)


def common_title(postings: list[dict], role: str) -> str:
    """The title employers use most, in its most common spelling."""
    if not postings:
        return role
    groups = Counter(frozenset(relevance.title_words(p["title"])) for p in postings)
    words = groups.most_common(1)[0][0]
    spellings = Counter(
        p["title"] for p in postings if frozenset(relevance.title_words(p["title"])) == words
    )
    return spellings.most_common(1)[0][0]


def role_name(title: str) -> str:
    """The role as a heading names it: "software engineer" becomes "Software Engineer".

    Only all-lowercase words change, so "iOS", "SAP" and "DevOps" keep their spelling.
    """
    words = title.split()
    return " ".join(
        word[0].upper() + word[1:]
        if word.islower() and (i == 0 or word not in SMALL_WORDS)
        else word
        for i, word in enumerate(words)
    )


def _share(value: float) -> str:
    return f"{round(100 * value)}%"


def _outlook(
    areas: Areas, headline: int | None, recent: float, top5: float | None, drops: int
) -> dict:
    """The score and its reason. Python writes both, so they cannot disagree."""
    _, base, wider = areas.pick(len)
    # Titles only, so the same postings always give the same score. The model's tags are
    # reported beside pay but never scored.
    senior = metrics.senior_share([relevance.title_seniority(p["title"]) for p in base])
    # Confidence comes from the postings the signals were computed from, as for every insight.
    outlook = metrics.hiring_outlook(headline, len(base), recent, top5, senior, drops=drops + wider)
    if not areas.everyone:
        return outlook | {"reason": outlook["note"], "rows": []}
    points = outlook["breakdown"]
    # (signal, points), or ("signal (why)", None) for one that could not be scored.
    rows = [
        (f"{headline:,} posting{'' if headline == 1 else 's'} in 30 days", points["headline"])
        if headline is not None
        else ("posting count (the total is unavailable)", None),
        (f"{_share(recent)} posted in the last 7 days", points["recent"]),
        (f"top 5 employers hold {_share(top5)}", points["top5"])
        if top5 is not None
        else ("employer spread (no employer is named)", None),
        (f"{_share(senior)} of titles stating a level are senior", points["senior"])
        if senior is not None
        else ("seniority (too few titles state a level)", None),
    ]
    signals = [
        f"{text} (+{n})" if n is not None else text.replace(" (", " not scored (", 1)
        for text, n in rows
    ]
    reason = f"Score {outlook['points']} of 5 (higher = harder to hire): {', '.join(signals)}."
    if outlook["note"]:
        reason += f" Note: {outlook['note']}."
    return outlook | {"reason": reason, "rows": rows}


def display_figures(
    areas: Areas,
    figures: dict[str, float],
    levels: dict[str, str],
    named: dict[str, list[str]],
    captured_at: str,
) -> dict:
    """The counts behind the sentences, for the web page's cards and bars.

    The brief states these only in prose. Each uses the same area choice and functions as its
    insight, so a card can never disagree with its sentence. They stay out of the brief.
    """
    _, pay_base, _ = areas.pick(lambda ps: sum(p["id"] in figures for p in ps))
    pay_figures = [(p["id"], figures[p["id"]]) for p in pay_base if p["id"] in figures]
    summary = metrics.pay_summary(pay_figures)
    values = [value for _, value in summary["figures"]]
    mix = Counter(levels.get(posting_id, "unstated") for posting_id, _ in summary["figures"])
    _, skill_base, _ = areas.pick(lambda ps: sum(bool(named.get(p["id"])) for p in ps))
    top = metrics.top_skills({p["id"]: named.get(p["id"], []) for p in skill_base})
    _, base, _ = areas.pick(len)
    advertisers = metrics.top_employers(base)
    return {
        "pay": {
            "n": summary["n"],
            "p25": summary["p25"],
            "median": summary["median"],
            "p75": summary["p75"],
            "low": min(values, default=None),
            "high": max(values, default=None),
            "levels": dict(sorted(mix.items())),
        },
        "skills": [(name, len(ids)) for name, ids in top],
        "skills_of": len(skill_base),
        "employers": [(name, len(ids)) for name, ids in advertisers],
        "employers_held": sum(len(ids) for _, ids in advertisers),
        "employers_of": len(base),
        "recent": len(metrics.recent_ids(base, captured_at, 7)),
        "recent_of": len(base),
    }


def convert_pay(
    areas: Areas,
    figures: dict[str, float],
    levels: dict[str, str],
    code: str,
    target: str,
    drops: int,
    asked_level: str | None,
) -> dict:
    """The pay sentence and band in another currency: the same rules on the converted figures.

    Converting after the figures are read keeps the INR and USD period rules on the originals.
    """
    rate = currency.rate(code, target)
    scaled = {posting_id: value * rate for posting_id, value in figures.items()}
    insight, band, _ = pay(areas, scaled, levels, target, drops, asked_level)
    return {
        "from_currency": code,
        "to_currency": target,
        "rate": rate,
        "as_of": currency.AS_OF,
        "salary_band": band.model_dump(),
        "pay_text": insight["text"],
    }


def build(state: dict) -> dict:
    """Everything numeric in the brief: insights, recommendations, outlook and notes."""
    postings, plan = state["postings"], state["search_plan"]
    request, country = state["hiring_request"], plan["country"].lower()
    headline = state.get("headline_count")
    areas = Areas(postings, request["location"], plan)
    drops = int(state["fetch_attempts"] >= MAX_ROUNDS and len(postings) < metrics.ENOUGH)

    records = {record["id"]: record for record in state.get("batch_results", [])}
    named = {i: r["skills"] for i, r in records.items()}
    levels = {i: r["seniority"] for i, r in records.items()}
    by_keyword = {i for i, r in records.items() if r["method"] == "keywords"}
    paid = {p["id"]: metrics.annual_pay(p, country) for p in postings}
    figures = {i: value for i, (value, _) in paid.items() if value is not None}

    insights: list[dict] = []
    band = SalaryBand(
        area=areas.searched, p25=None, p75=None, text=f"{NOT_ENOUGH_PAY}: no postings retrieved"
    )
    top_skills: list[str] = []
    recent, top5, outliers = 0.0, None, 0
    code, wanted = currency.CURRENCY_OF.get(country), state.get("currency")
    conversion = None
    if postings:
        demand_insight = demand(
            areas,
            headline,
            state.get("total_counts", []),
            plan["title_variants"][0],
            drops,
        )
        asked_level = request.get("seniority")
        pay_insight, band, outliers = pay(areas, figures, levels, code or "", drops, asked_level)
        if wanted and code and wanted != code and figures:
            conversion = convert_pay(areas, figures, levels, code, wanted, drops, asked_level)
        skill_insight, top_skills = skills(areas, named, by_keyword, drops)
        employer_insight, top5 = employers(areas, drops)
        long_window = plan["max_days_old"] > 30
        recency_insight, recent = recency(areas, state["captured_at"], long_window, drops)
        insights = [demand_insight, pay_insight, skill_insight, employer_insight, recency_insight]

    shown = (
        display_figures(areas, figures, levels, named, state["captured_at"]) if postings else None
    )

    recommendations = Recommendations(
        job_title=role_name(common_title(postings, request["role"])),
        salary_band=band,
        top_skills=top_skills,
    )
    thin = len(figures) < metrics.MEDIUM_FROM
    return {
        "place": areas.searched,
        "insights": insights,
        "recommendations": recommendations.model_dump(),
        "outlook": _outlook(areas, headline, recent, top5, drops),
        "display": shown,
        "conversion": conversion,
        "notes": {
            "search_area": areas.searched,
            "postings_in_place": len(areas.inside),
            "postings_outside_place": len(postings) - len(areas.inside),
            "location_unclear": areas.unclear,
            "pay_rules": dict(Counter(rule for value, rule in paid.values() if value is not None)),
            "pay_unreadable": sum(
                value is None and why not in metrics.NOT_STATED for value, why in paid.values()
            ),
            "outliers_removed": outliers,
            "pay_note": f"Pay is thin: only {len(figures)} posting(s) disclose a usable salary."
            if thin
            else "",
            "postings_naming_skill": sum(bool(named.get(p["id"])) for p in postings),
            "skills_rejected": sum(len(r["rejected"]) for r in records.values()),
            "keyword_fallback_postings": len(by_keyword),
            "postings_without_extraction": sum(r["method"] == "missing" for r in records.values()),
        },
    }
