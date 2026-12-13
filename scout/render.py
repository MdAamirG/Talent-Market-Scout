"""Turn a MarketBrief (as a dict) into Markdown for people to read."""

import json
from collections import Counter

from scout.currency import converted_note
from scout.relevance import in_area

LINKS_SHOWN = 5  # the JSON keeps every evidence ID


def _evidence(ids: list[str], urls: dict[str, str]) -> str:
    """Links to the first few postings. Query strings are tracking data, so they are removed."""
    links = [
        f"[{posting_id}]({urls[posting_id].split('?')[0]})" if urls.get(posting_id) else posting_id
        for posting_id in ids[:LINKS_SHOWN]
    ]
    more = len(ids) - len(links)
    if more > 0:
        links.append(f"and {more} more in brief.json")
    return ", ".join(links) or "none"


def _bullets(items: list[str]) -> list[str]:
    return [f"- {item}" for item in items] or ["- none"]


def _models(calls: list[dict]) -> list[str]:
    """One line per model, naming the nodes it answered, so a fallback stands out."""
    nodes: dict[str, list[str]] = {}
    for call in calls:
        nodes.setdefault(call["model"], []).append(call["node"])
    return [
        f"model_used {model}: "
        + ", ".join(f"{node} × {n}" if n > 1 else node for node, n in Counter(names).items())
        for model, names in nodes.items()
    ]


def plan_lines(review: dict) -> list[str]:
    """What the recruiter approved and changed, for the run notes."""
    changes = [f"added {title}" for title in review["titles_added"]]
    changes += [f"removed {title}" for title in review["titles_removed"]]
    if review["target_n"] != review["target_planned"]:
        changes.append(f"target {review['target_planned']} -> {review['target_n']}")
    edits = "; ".join(changes) or "none"
    if review["edits_rejected"]:
        edits = "refused twice, so the original plan was searched"
    return [
        f"Approved plan: {'; '.join(review['titles'])}. {review['area']}, last "
        f"{review['max_days_old']} days, target {review['target_n']}",
        f"Plan edits: {edits}",
    ]


def currency_line(notes: dict) -> str:
    """Which currency, where the choice came from, and what was done with it."""
    choice = notes["currency"]
    source = "from the request" if choice["source"] == "request" else "from memory"
    line = f"Currency: {choice['code']} ({source})"
    if not choice["pay_currency"]:
        return f"{line}; there is no fixed rate for this country's pay, so it is not converted"
    if choice["pay_currency"] == choice["code"]:
        return f"{line}; pay is already in {choice['code']}"
    return f"{line}; adverts pay in {choice['pay_currency']}"


def _run_notes(notes: dict) -> list[str]:
    asked = [
        f"Asked: {question} Answered: {answer}"
        for question, answer in zip(notes["questions_asked"], notes["answers_given"], strict=True)
    ]
    rules = ", ".join(f"{rule} × {n}" for rule, n in notes["pay_rules"].items())
    lines = [
        f"Search area: {notes['search_area']}",
        f"Relevant postings analysed: {notes['postings_analysed']} (target {notes['target_n']})",
        f"In the requested place: {notes['postings_in_place']}; outside it: "
        f"{notes['postings_outside_place']} (location unclear: {notes['location_unclear']})",
        f"Excluded by the title rule: {notes['excluded_count']}"
        + (f", e.g. {'; '.join(notes['excluded_titles'])}" if notes["excluded_titles"] else ""),
        f"Fetch rounds: {notes['fetch_attempts']}",
        f"Pay rules used: {rules or 'none'}; unreadable: {notes['pay_unreadable']}; "
        f"outliers removed: {notes['outliers_removed']}",
        f"Postings naming a skill: {notes['postings_naming_skill']}; "
        f"claimed skills rejected: {notes['skills_rejected']}",
    ]
    if notes["pay_note"]:
        lines.append(notes["pay_note"])
    if notes["keyword_fallback_postings"]:
        lines.append(f"Keyword matching used for {notes['keyword_fallback_postings']} postings")
    if notes["postings_without_extraction"]:
        lines.append(f"No extraction for {notes['postings_without_extraction']} postings")
    lines += [
        f"Total for '{c['title']}' {in_area(c['area'])}, {c['max_days_old']} days"
        f"{', filtered' if c['filtered'] else ''}: {c['count']:,}"
        for c in notes["total_counts"]
    ]
    if notes.get("currency"):
        lines.append(currency_line(notes))
    if review := notes.get("plan_review"):
        lines += plan_lines(review)
    lines += asked + notes["assumptions"] + notes["widenings"]
    lines += [f"Search: {line}" for line in notes["searches"]]
    lines += [f"No saved response: {line}" for line in notes["replay_misses"]]
    lines += [f"Not run, call limit reached: {line}" for line in notes["searches_not_run"]]
    lines += [f"Problem: {line}" for line in notes["errors"]]
    lines += [f"Fallback: {line}" for line in notes["fallbacks"]]
    lines += _models(notes["model_used"])
    return _bullets(lines)


def _band_line(band: dict, conversion: dict | None) -> str:
    if not conversion:
        return band["text"]
    return (
        f"{conversion['salary_band']['text']} ({converted_note(conversion['as_of'])}; "
        f"as advertised: {band['text']})"
    )


def _insight_text(insight: dict, conversion: dict | None) -> list[str]:
    """A converted pay sentence, with the advertised one under it."""
    if not conversion or insight["dimension"] != "pay":
        return [insight["text"], ""]
    note = converted_note(conversion["as_of"])
    return [
        f"{conversion['pay_text']} ({note[0].upper()}{note[1:]}.)",
        "",
        f"As advertised: {insight['text']}",
        "",
    ]


def to_markdown(brief: dict, postings: list[dict], heading: str) -> str:
    urls = {p["id"]: p.get("url") for p in postings}
    outlook, advice = brief["hiring_outlook"], brief["recommendations"]
    conversion = brief.get("pay_conversion")
    lines = [
        f"# Talent market brief: {heading}",
        "",
        brief["summary"],
        "",
        f"## Hiring outlook: {outlook['label']} ({outlook['confidence']} confidence)",
        "",
        outlook["reason"],
        "",
        "## Recommendations",
        "",
        f"- **Job title:** {advice['job_title']}",
        f"- **Salary band ({advice['salary_band']['area']}):** "
        f"{_band_line(advice['salary_band'], conversion)}",
        f"- **Top skills:** {', '.join(advice['top_skills']) or 'none named often enough'}",
        "",
        "## Insights",
        "",
    ]
    for insight in brief["insights"]:
        lines += [
            f"### {insight['dimension'].title()}",
            "",
            *_insight_text(insight, conversion),
            f"*{insight['confidence']} confidence · {insight['n_postings']} postings · "
            f"{insight['area']}*",
            "",
            f"Evidence: {_evidence(insight['evidence_ids'], urls)}",
            "",
        ]
    if not brief["insights"]:
        lines += ["No data.", ""]
    lines += ["## Run notes", "", *_run_notes(brief["run_notes"]), ""]
    return "\n".join(lines)


def files(result: dict) -> tuple[str, str]:
    """(brief.json, brief.md) for a finished run: one text for the CLI and the web downloads."""
    brief = result["brief"]
    heading = f"{result['hiring_request']['role']}, {result['metrics']['place']}"
    return (
        json.dumps(brief, indent=2, ensure_ascii=False) + "\n",
        to_markdown(brief, result["postings"], heading),
    )
