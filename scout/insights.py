"""Turn the postings into the brief's numbers, sentences and recommendations.

Python writes every sentence here, so each number traces to the posting IDs beside it.
"""

from collections import Counter
from collections.abc import Callable

from scout import metrics, relevance
from scout.relevance import in_area
from scout.schemas import Insight, Recommendations, SalaryBand

NOT_ENOUGH_PAY = "not enough disclosed pay to recommend a band"
MAX_ROUNDS = 3


def money(value: float, country: str) -> str:
    """Indian pay is read in lakhs; elsewhere in whole units."""
    if country == "in":
        return f"₹{value / 100_000:.1f} lakh"
    symbol = {"us": "$", "gb": "£"}.get(country, "")
    return f"{symbol}{value:,.0f}"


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
    """The postings tagged with the requested place, and all of them, with a label for each."""

    def __init__(self, postings: list[dict], requested: str, plan: dict):
        country = plan["country"].lower()
        country_name = relevance.COUNTRY_NAMES.get(country, country.upper())
        self.name = requested or country_name
        # What the first search covered: a radius around a city, or the place as named.
        radius = plan["radius_km"] if requested else 0
        self.searched = f"within {radius} km of {requested}" if radius else self.name
        self.everyone = postings
        self.city = [p for p in postings if relevance.location_class(p, requested) == "city"]
        self.unclear = sum(
            relevance.location_class(p, requested) == "unclear" for p in self.everyone
        )
        # True once broadening has moved the search beyond the place asked for.
        self.widened = bool(plan["state"]) or bool(requested and not plan["where"])
        all_tagged = len(self.city) == len(postings)
        self.city_label = self.searched if all_tagged and not self.widened else self.name
        if plan["state"]:
            self.wider = plan["state"]
        else:
            self.wider = self.searched if plan["where"] else country_name

    def pick(self, count: Callable[[list[dict]], int]) -> tuple[str, list[dict], int]:
        """(area name, postings to compute over, confidence levels to drop)."""
        enough_here = metrics.area_scope(count(self.city), count(self.everyone)) == "city"
        if enough_here or len(self.city) == len(self.everyone):
            return self.city_label, self.city, 0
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
    if len(areas.city) != len(postings):
        text += f", {len(areas.city)} of them in {areas.name} itself"
    text += "."
    # The count is for the place asked for, but the evidence is every posting analysed.
    area = areas.searched
    if areas.widened and len(areas.city) != len(postings):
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
    country: str,
    drops: int,
    asked_level: str | None = None,
) -> tuple[dict, SalaryBand, int]:
    """(insight, recommended band, outliers removed)."""
    area, base, wider = areas.pick(lambda ps: sum(p["id"] in figures for p in ps))
    summary = metrics.pay_summary([(p["id"], figures[p["id"]]) for p in base if p["id"] in figures])
    ids = [posting_id for posting_id, _ in summary["figures"]]
    band = SalaryBand(area=area, p25=summary["p25"], p75=summary["p75"], text="")

    if summary["median"] is not None:
        low, mid, high = (money(summary[k], country) for k in ("p25", "median", "p75"))
        text = (
            f"Disclosed pay {in_area(area)}: median {mid} a year, middle half {low} to {high}, "
            f"from {len(ids)} of {len(base)} postings."
        )
        band.text = f"{low} to {high} a year"
    elif ids:
        amounts = ", ".join(money(value, country) for _, value in summary["figures"])
        text = (
            f"Only {len(ids)} of {len(base)} postings {in_area(area)} disclose pay ({amounts}), "
            "which is not enough for a band."
        )
        listed = "; ".join(f"{money(v, country)} (posting {i})" for i, v in summary["figures"])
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
        local = [money(figures[p["id"]], country) for p in areas.city if p["id"] in figures]
        text += f" In {areas.name} itself: {', '.join(local) or 'no disclosed pay'}."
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


def _outlook(
    areas: Areas, headline: int | None, recent: float, top5: float | None, drops: int
) -> dict:
    """The score, plus a plain reason used if the model's wording is unavailable."""
    _, base, wider = areas.pick(len)
    # Titles only, so the same postings always give the same score. The model's tags are
    # reported beside pay but never scored.
    senior = metrics.senior_share([relevance.title_seniority(p["title"]) for p in base])
    # Confidence comes from the postings the signals were computed from, as for every insight.
    outlook = metrics.hiring_outlook(headline, len(base), recent, top5, senior, drops=drops + wider)
    if not areas.everyone:
        return outlook | {"reason": outlook["note"]}
    signals = [
        f"{headline:,} postings match the main title"
        if headline is not None
        else "the total match count is unavailable",
        f"{round(100 * recent)}% were posted in the last 7 days",
    ]
    if top5 is not None:
        signals.append(f"the top five employers hold {round(100 * top5)}%")
    if senior is not None:
        signals.append(f"{round(100 * senior)}% of titles stating a level are senior")
    reason = f"Demand signals: {'; '.join(signals)}."
    if outlook["note"]:
        reason += f" Note: {outlook['note']}."
    return outlook | {"reason": reason}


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
    if postings:
        demand_insight = demand(
            areas,
            headline,
            state.get("total_counts", []),
            plan["title_variants"][0],
            drops,
        )
        pay_insight, band, outliers = pay(
            areas, figures, levels, country, drops, request.get("seniority")
        )
        skill_insight, top_skills = skills(areas, named, by_keyword, drops)
        employer_insight, top5 = employers(areas, drops)
        long_window = plan["max_days_old"] > 30
        recency_insight, recent = recency(areas, state["captured_at"], long_window, drops)
        insights = [demand_insight, pay_insight, skill_insight, employer_insight, recency_insight]

    recommendations = Recommendations(
        job_title=common_title(postings, request["role"]),
        salary_band=band,
        top_skills=top_skills,
    )
    thin = len(figures) < metrics.MEDIUM_FROM
    return {
        "place": areas.searched,
        "insights": insights,
        "recommendations": recommendations.model_dump(),
        "outlook": _outlook(areas, headline, recent, top5, drops),
        "notes": {
            "search_area": areas.searched,
            "postings_in_place": len(areas.city),
            "postings_outside_place": len(postings) - len(areas.city),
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
