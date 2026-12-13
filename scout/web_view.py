"""The static parts of the web page, as HTML strings. app.py draws them with st.html.

Everything that came from a posting, a model or the user goes through `esc` first. Numbers come
from the brief and the run's metrics; none is worked out here. The design is in docs/design/.
"""

import re
from base64 import b64encode
from collections.abc import Iterable
from datetime import datetime
from html import escape

from scout import metrics
from scout.currency import CURRENCY_OF, SYMBOLS, converted_note, money
from scout.render import currency_line, plan_lines

REPO = "https://github.com/MdAamirG/Talent-Market-Scout"
NOT_ENOUGH = "Not enough data"
# (background, text) for each badge; every pair is at least 4.5:1.
BADGES = {
    "green": ("#DCFCE7", "#166534"),
    "amber": ("#FEF3C7", "#8A4B00"),
    "red": ("#FEE2E2", "#991B1B"),
    "grey": ("#F1F4F9", "#334155"),
}
OUTLOOK_COLOUR = {"Favourable": "green", "Competitive": "amber", "Hard to fill": "red"}
CONFIDENCE_COLOUR = {"High": "green", "Medium": "amber", "Low": "grey"}
METER = {"green": "#16A34A", "amber": "#F59E0B", "red": "#DC2626"}


def _svg(size: int, box: int, body: str, style: str = "") -> str:
    """An icon as an image: st.html strips inline <svg>, but keeps a data: image."""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 {box} {box}" fill="none">{body}</svg>'
    )
    data = b64encode(svg.encode()).decode()
    return (
        f'<img src="data:image/svg+xml;base64,{data}" width="{size}" height="{size}" alt="" '
        f'style="flex:none;{style}">'
    )


def _icon(path: str, colour: str, size: int = 18, width: float = 2.5) -> str:
    return _svg(
        size,
        24,
        f'<path d="{path}" stroke="{colour}" stroke-width="{width}" stroke-linecap="round"/>',
    )


LOGO = _svg(
    32,
    32,
    '<rect width="32" height="32" rx="8" fill="#2E5BFF"/>'
    '<circle cx="14" cy="14" r="6" stroke="#fff" stroke-width="2.5"/>'
    '<path d="M18.5 18.5 24 24" stroke="#fff" stroke-width="2.5" stroke-linecap="round"/>',
)
INFO = _svg(
    20,
    24,
    '<g stroke="#2E5BFF" stroke-width="2"><circle cx="12" cy="12" r="10"/>'
    '<path d="M12 11v6M12 7.5v.5"/></g>',
    "margin-top:1px",
)
CIRCLE = _svg(18, 24, '<circle cx="12" cy="12" r="7" stroke="#A3ADBB" stroke-width="2"/>')
PAUSE = "M9 6v12M15 6v12"
TICK = "M5 12.5 10 17 19 7"
# A name=value pair in a logged search line, such as where='Austin' or page=2.
PARAM = re.compile(r"(\w+)=('[^']*'|[^,]+)")


def esc(value: object) -> str:
    return escape(str(value))


def badge(text: str, colour: str) -> str:
    background, ink = BADGES[colour]
    return f'<span class="tms-chip" style="background:{background};color:{ink}">{esc(text)}</span>'


def _card(body: str, gap: int = 0, style: str = "") -> str:
    return f'<div class="tms-card tms-col" style="gap:{gap}px;{style}">{body}</div>'


def _title(title: str, right: str = "") -> str:
    return f'<div class="tms-between"><h2>{title}</h2>{right}</div>'


def _note(text: str, size: int = 13) -> str:
    return f'<div class="tms-muted" style="font-size:{size}px;line-height:1.45">{esc(text)}</div>'


# --- header, banner and the pause ------------------------------------------------------------


def header(compact: bool = False) -> str:
    """The pause screen uses a shorter header, with no strapline or link."""
    name = '<div class="tms-display" style="font-size:18px">Talent Market Scout</div>'
    link = ""
    if not compact:
        name += (
            '<div class="tms-muted" style="font-size:13px">'
            "Evidence-backed talent market briefs from real job postings</div>"
        )
        link = f'<a href="{REPO}" style="font-size:14px;font-weight:500">View on GitHub</a>'
    return (
        '<div class="tms tms-header"><div class="tms-header-in">'
        f'<div style="display:flex;align-items:center;gap:12px">{LOGO}<div>{name}</div></div>'
        f"{link}</div></div>"
    )


def banner(live: bool, used: int, budget: int) -> str:
    if live:
        text = (
            "<strong>Live mode.</strong> Searches with no saved response call Adzuna. "
            f"{used} of {budget} calls used."
        )
    else:
        text = (
            "<strong>Public demo, replay mode.</strong> Job searches use recorded Adzuna "
            f"responses (the free key allows only {budget} calls), so the recorded requests below "
            "return full results. The agent, Gemini, the clarifying pause and the analysis all run "
            "live. To search any role, run it locally with your own Adzuna key."
        )
    return f'<div class="tms tms-banner" role="note">{INFO}<div>{text}</div></div>'


def waiting_request(request: str) -> str:
    return (
        '<div class="tms tms-card tms-row" style="gap:12px;align-items:flex-end">'
        '<div class="tms-col" style="flex:999 1 360px;gap:6px">'
        '<div style="font-size:14px;font-weight:600">Hiring request</div>'
        f'<div class="tms-wait-input">{esc(request)}</div></div>'
        '<div class="tms-wait-button">Waiting for you</div></div>'
    )


def pause_heading(request: str) -> str:
    return (
        '<div class="tms" style="display:flex;gap:14px;align-items:flex-start">'
        '<div style="flex:none;width:40px;height:40px;border-radius:10px;background:#EEF3FF;'
        'display:flex;align-items:center;justify-content:center">'
        f"{_icon('M9 5v14M15 5v14', '#2E5BFF', 20, 2.2)}</div><div>"
        '<h1 class="tms-pause-title">The agent needs a bit more detail</h1>'
        '<p style="margin-top:6px;font-size:15px;line-height:1.55;color:#445063">'
        f'"{esc(request)}" could mean several jobs and places. Your answers resume the same run '
        "from its checkpoint.</p></div></div>"
    )


def plan_heading() -> str:
    return (
        '<div class="tms" style="display:flex;gap:14px;align-items:flex-start">'
        '<div style="flex:none;width:40px;height:40px;border-radius:10px;background:#EEF3FF;'
        'display:flex;align-items:center;justify-content:center">'
        f"{_icon('M9 5v14M15 5v14', '#2E5BFF', 20, 2.2)}</div><div>"
        '<h1 class="tms-pause-title">Check the search plan</h1>'
        '<p style="margin-top:6px;font-size:15px;line-height:1.55;color:#445063">'
        "Nothing has been searched yet. Your approval resumes the same run from its "
        "checkpoint.</p></div></div>"
    )


def plan_facts(plan: dict) -> str:
    """Where and how far back the search looks. These two are shown, not edited."""
    rows = {
        "Area": plan["area"],
        "Radius": f"{plan['radius_km']} km" if plan["radius_km"] else "none, the whole area",
        "Date window": f"last {plan['max_days_old']} days",
    }
    cells = "".join(
        f'<div><p class="tms-lbl">{name}</p>'
        f'<p style="margin-top:4px;font-size:15px;font-weight:600">{esc(value)}</p></div>'
        for name, value in rows.items()
    )
    return f'<div class="tms" style="display:flex;gap:32px;flex-wrap:wrap">{cells}</div>'


def small_print(text: str) -> str:
    return f'<div class="tms tms-muted" style="font-size:13px">{esc(text)}</div>'


def pause_note() -> str:
    return small_print("A vague answer gets one more round, then the agent records an assumption.")


def steps_so_far(done: list[str], questions: int = 0) -> str:
    """The nodes that have run, the pause, and what is still to come."""
    step = '<div class="tms-step">{icon}<span>{text}</span></div>'
    lines = []
    for number, node in enumerate(done):
        text = esc(node)
        if node == "assess_clarity" and number == len(done) - 1:
            plural = "" if questions == 1 else "s"
            text += f' <span class="tms-muted">· unclear, {questions} question{plural}</span>'
        lines.append(step.format(icon=_icon(TICK, "#15803D"), text=text))
    # No questions means this is the plan pause.
    node, later = ("ask_user", "plan_search, ") if questions else ("review_plan", "apply_plan, ")
    paused = f'<span style="font-weight:600;color:#1D3FC4">{node} · paused</span>'
    lines.append(step.format(icon=_icon(PAUSE, "#2E5BFF"), text=paused))
    lines.append(
        f'<div class="tms-step" style="color:#636D7C">{CIRCLE}'
        f"<span>{later}fetch, analyse, brief</span></div>"
    )
    body = '<h2 style="font-size:16px">Steps so far</h2>'
    body += f'<div class="tms-col" style="gap:12px;font-size:14px">{"".join(lines)}</div>'
    return f'<div class="tms">{_card(body, 14)}</div>'


# --- the brief -------------------------------------------------------------------------------


def title(brief: dict) -> str:
    notes = brief["run_notes"]
    return (
        f'<div class="tms"><h1 class="tms-title">{esc(brief["recommendations"]["job_title"])} '
        f'<span class="tms-muted" style="font-weight:600">· {esc(notes["search_area"])}</span>'
        "</h1></div>"
    )


def summary(result: dict) -> str:
    """The badges, when the data was captured, and the model's summary."""
    brief, outlook = result["brief"], result["brief"]["hiring_outlook"]
    captured = result.get("captured_at")
    when = f"Captured {datetime.fromisoformat(captured):%-d %b %Y} · " if captured else ""
    when += f"Adzuna, last {result['search_plan']['max_days_old']} days"
    # The brief must carry a label even with no postings; on screen that would read as a verdict.
    if result["metrics"]["outlook"]["points"] is None:
        verdict = badge("Outlook: not assessed", "grey")
    else:
        verdict = badge(f"Outlook: {outlook['label']}", OUTLOOK_COLOUR[outlook["label"]])
    return (
        '<div class="tms"><div class="tms-row">'
        + verdict
        + badge(f"{outlook['confidence']} confidence", CONFIDENCE_COLOUR[outlook["confidence"]])
        + f'<span class="tms-muted" style="font-size:13px">{when}</span></div>'
        + f'<p class="tms-summary">{esc(brief["summary"])}</p></div>'
    )


def _short_band(low: float, high: float, code: str) -> str:
    """The band in the space a card has: $126k–$187k, or ₹11.0–15.6L."""
    if code == "INR":
        return f"₹{low / 100_000:.1f}–{high / 100_000:.1f}L"
    symbol = SYMBOLS.get(code, "")
    return f"{symbol}{low / 1000:.0f}k–{symbol}{high / 1000:.0f}k"


def _kpi(label: str, figure: str, under: str) -> str:
    return (
        f'<div class="tms-card" style="padding:20px"><p class="tms-lbl">{label}</p>'
        f'<div class="tms-display tms-figure">{figure}</div>'
        f'<div class="tms-muted" style="font-size:13px;margin-top:4px">{under}</div></div>'
    )


def _kpis(result: dict, shown: dict | None, pay: dict | None, code: str) -> str:
    notes = result["brief"]["run_notes"]
    analysed, total = notes["postings_analysed"], notes["headline_count"]
    figure = f"{analysed:,}"
    # "of N" only if every posting analysed is among Adzuna's N for the place asked for.
    if total is not None and total >= analysed and not notes["postings_outside_place"]:
        figure += f' <span class="tms-muted" style="font-size:18px">of {total:,}</span>'
    cards = [_kpi("Postings analysed", figure, "Relevant after the title filter")]

    pay = pay or {"median": None, "n": 0}
    if pay["median"] is None:
        few = f"{NOT_ENOUGH}: {pay['n']} disclosed, {metrics.MIN_SAMPLE} needed"
        cards += [_kpi("Median pay", "—", few), _kpi("Pay band", "—", few)]
    else:
        cards += [
            _kpi(
                "Median pay",
                money(pay["median"], code),
                f"a year · {pay['n']} disclosed salaries",
            ),
            _kpi(
                "Pay band",
                _short_band(pay["p25"], pay["p75"], code),
                "Middle half of disclosed pay",
            ),
        ]

    if shown and shown["recent_of"]:
        share = round(100 * shown["recent"] / shown["recent_of"])
        under = f"{shown['recent']} of {shown['recent_of']} postings"
        cards.append(_kpi("Posted in last 7 days", f"{share}%", under))
    else:
        cards.append(_kpi("Posted in last 7 days", "—", f"{NOT_ENOUGH}: no postings"))
    return f'<div class="tms-kpis">{"".join(cards)}</div>'


def _outlook(brief: dict, computed: dict) -> str:
    outlook = brief["hiring_outlook"]
    label, points = outlook["label"], computed["points"]
    colour = OUTLOOK_COLOUR[label]
    confidence = badge(outlook["confidence"], CONFIDENCE_COLOUR[outlook["confidence"]])
    body = _title("Hiring outlook", confidence)
    if points is None:
        body += f'<div style="font-size:15px;font-weight:600">{NOT_ENOUGH} to score it</div>'
        body += _note(outlook["reason"], 14)
    else:
        body += (
            '<div style="display:flex;align-items:baseline;gap:10px">'
            f'<span class="tms-display" style="font-size:40px">{points}'
            '<span class="tms-muted" style="font-size:20px"> / 5</span></span>'
            f'<span style="font-size:15px;font-weight:600;color:{BADGES[colour][1]}">'
            f"{esc(label)}</span></div>"
        )
    filled = points or 0
    segments = "".join(
        f'<div style="background:{METER[colour]}"></div>' if n < filled else "<div></div>"
        for n in range(5)
    )
    body += f'<div class="tms-meter" aria-hidden="true">{segments}</div>'
    body += (
        '<div class="tms-between tms-muted" style="font-size:12px;margin-top:-8px">'
        "<span>Favourable</span><span>Hard to fill</span></div>"
    )
    rows = []
    for text, scored in computed["rows"]:
        name = esc(text[0].upper() + text[1:])
        if scored is None:
            value = '<span class="tms-muted">not scored</span>'
        else:
            value = f'<strong class="{"" if scored else "tms-muted"}">+{scored}</strong>'
        rows.append(f'<div class="tms-score"><span>{name}</span>{value}</div>')
    body += f'<div class="tms-col" style="font-size:14px">{"".join(rows)}</div>'
    return _card(body, 16)


def _recommendations(brief: dict, shown: dict | None) -> str:
    advice, conversion = brief["recommendations"], brief.get("pay_conversion")
    band = conversion["salary_band"] if conversion else advice["salary_band"]
    head = (
        '<div><p class="tms-lbl">{}</p><div style="font-size:18px;font-weight:600;margin-top:6px">'
    )
    body = _title("Recommendations")
    body += head.format("Job title") + f"{esc(advice['job_title'])}</div></div>"
    if band["p25"] is None:
        value, under = NOT_ENOUGH, band["text"]
    else:
        value = band["text"]
        under = f"Middle half of {shown['pay']['n']} disclosed salaries, {band['area']}"
    if conversion:
        under += f", {converted_note(conversion['as_of'])}"
    body += head.format("Salary band") + f"{esc(value)}</div>"
    body += f'<div class="tms-muted" style="font-size:13px;margin-top:2px">{esc(under)}</div></div>'
    chips = "".join(badge(skill, "grey") for skill in advice["top_skills"])
    chips = chips or _note(f"{NOT_ENOUGH}: no skill was named often enough")
    body += (
        '<div><p class="tms-lbl">Top skills</p>'
        f'<div class="tms-row" style="margin-top:8px">{chips}</div></div>'
    )
    return _card(body, 18)


def _heading_for(name: str, insight: dict | None) -> str:
    if not insight:
        return _title(name)
    level = insight["confidence"]
    return _title(name, badge(f"{level} · {insight['n_postings']}", CONFIDENCE_COLOUR[level]))


def _elsewhere(insight: dict | None, search_area: str) -> str:
    """A card computed over a wider area than the one searched says so."""
    if insight and insight["area"] != search_area:
        return _note(f"These figures cover {insight['area']}.")
    return ""


def _bar_money(value: float, code: str) -> str:
    """Three labels share one narrow line, so lakh is shortened to L."""
    return f"₹{value / 100_000:.1f}L" if code == "INR" else money(value, code)


def _converted(pay: dict | None, conversion: dict | None) -> dict | None:
    """The cards' pay figures in the reader's currency."""
    if not pay or not conversion:
        return pay
    keys = ("p25", "median", "p75", "low", "high")
    return pay | {k: pay[k] * conversion["rate"] for k in keys if pay[k] is not None}


def _pay(
    insight: dict | None,
    pay: dict | None,
    code: str,
    search_area: str,
    conversion: dict | None = None,
) -> str:
    body = _heading_for("Pay", insight)
    if not pay or pay["median"] is None:
        count = pay["n"] if pay else 0
        body += (
            f'<div style="font-size:14px">{NOT_ENOUGH}: {count} disclosed '
            f"salar{'y' if count == 1 else 'ies'}, and a band needs {metrics.MIN_SAMPLE}.</div>"
        )
    else:
        low, span = pay["low"], (pay["high"] - pay["low"]) or 1
        at = {key: 100 * (pay[key] - low) / span for key in ("p25", "median", "p75")}
        p25, median, p75 = (_bar_money(pay[key], code) for key in ("p25", "median", "p75"))
        body += (
            '<div class="tms-band" aria-hidden="true">'
            '<div style="left:0;right:0;top:22px;height:6px;border-radius:3px;background:#EEF1F5">'
            "</div>"
            f'<div style="left:{at["p25"]:.1f}%;width:{at["p75"] - at["p25"]:.1f}%;top:16px;'
            'height:18px;border-radius:6px;background:#C9D7FF"></div>'
            f'<div style="left:{at["median"]:.1f}%;top:10px;width:3px;height:30px;'
            'border-radius:2px;background:#2E5BFF"></div></div>'
            '<div class="tms-between tms-muted" style="font-size:13px;margin-top:-12px">'
            f"<span>P25 {p25}</span>"
            f'<span style="color:#0F172A;font-weight:600">Median {median}'
            f"</span><span>P75 {p75}</span></div>"
        )
    if pay and pay["levels"]:
        mix = ", ".join(f"{n} {level}" for level, n in pay["levels"].items())
        body += (
            '<div style="font-size:14px;line-height:1.5;color:#273142">'
            f"Levels among them: {esc(mix)}.</div>"
        )
    body += _note("Only Adzuna's salary fields count as disclosed pay.")
    if conversion:
        note = converted_note(conversion["as_of"])
        body += _note(f"From {conversion['from_currency']}, {note}.")
    return _card(body + _elsewhere(insight, search_area), 14)


def _bars(rows: Iterable[tuple[str, int]], colour: str, suffix: str = "") -> str:
    rows = list(rows)
    largest = max((count for _, count in rows), default=1)
    return "".join(
        '<div class="tms-col" style="gap:4px">'
        f'<div class="tms-between" style="font-size:14px"><span>{esc(name)}</span>'
        f'<span class="tms-muted" style="white-space:nowrap">{count}{suffix}</span></div>'
        f'<div class="tms-bar"><div class="tms-fill" style="width:{100 * count / largest:.0f}%;'
        f'background:{colour}"></div></div></div>'
        for name, count in rows
    )


def _skills(insight: dict | None, shown: dict | None, search_area: str) -> str:
    body = _heading_for("Skills named", insight)
    if shown and shown["skills"]:
        body += _bars(shown["skills"], "#2E5BFF", f" of {shown['skills_of']}")
        body += _note("Adzuna cuts descriptions short, so real shares are likely higher.")
    else:
        body += (
            f'<div style="font-size:14px">{NOT_ENOUGH}: no skill is named in two postings.</div>'
        )
    return _card(body + _elsewhere(insight, search_area), 12)


def _employers(insight: dict | None, shown: dict | None, search_area: str) -> str:
    body = _heading_for("Top employers", insight)
    if shown and shown["employers"]:
        body += _bars(shown["employers"], "#0F766E")
        share = round(100 * shown["employers_held"] / shown["employers_of"])
        body += _note(f"Together they hold {share}% of {shown['employers_of']} postings.")
    else:
        body += f'<div style="font-size:14px">{NOT_ENOUGH}: no employer is named.</div>'
    return _card(body + _elsewhere(insight, search_area), 12)


def dashboard(result: dict) -> str:
    """The KPI cards, the outlook and recommendations, and the pay, skill and employer cards."""
    brief, computed = result["brief"], result["metrics"]
    shown = computed["display"]
    country = result["search_plan"]["country"].lower()
    area = brief["run_notes"]["search_area"]
    found = {insight["dimension"]: insight for insight in brief["insights"]}
    conversion = brief.get("pay_conversion")
    code = conversion["to_currency"] if conversion else CURRENCY_OF.get(country, "")
    pay = _converted(shown["pay"] if shown else None, conversion)
    return (
        '<div class="tms tms-col" style="gap:20px">'
        + _kpis(result, shown, pay, code)
        + '<div class="tms-pair">'
        + _outlook(brief, computed["outlook"])
        + _recommendations(brief, shown)
        + '</div><div class="tms-trio">'
        + _pay(found.get("pay"), pay, code, area, conversion)
        + _skills(found.get("skills"), shown, area)
        + _employers(found.get("employers"), shown, area)
        + "</div></div>"
    )


def _searches(searches: list[str]) -> list[str]:
    """One plain line per search, with its pages together. The exact parameters are listed lower
    down, in the full run notes."""
    pages: dict[str, list[int]] = {}
    for line in searches:
        found = {key: value.strip("'") for key, value in PARAM.findall(line)}
        place = found.get("where") or found.get("location1") or found.get("location0", "")
        if "distance" in found:
            place = f"{found['distance']} km of {place}"
        text = f"{found.get('title_only', '')}, {place or found.get('country', '').upper()}"
        if found.get("max_days_old", "30") != "30":
            text += f", last {found['max_days_old']} days"
        if "what_exclude" in found:
            text += f", excluding {found['what_exclude']}"
        if "category" in found:
            text += f", category {found['category']}"
        pages.setdefault(text, []).append(int(found.get("page", 1)))
    return [f"{text}, {_pages(numbers)}" for text, numbers in pages.items()]


def _pages(numbers: list[int]) -> str:
    ordered = sorted(set(numbers))
    if len(ordered) == 1:
        return f"page {ordered[0]}"
    if ordered == list(range(ordered[0], ordered[-1] + 1)):
        return f"pages {ordered[0]}–{ordered[-1]}"
    return "pages " + ", ".join(map(str, ordered))


def run_notes(notes: dict) -> str:
    """The short view; app.py adds the evidence links and the full notes under it."""
    asked = "".join(
        f"<div><strong>{esc(question)}</strong> {esc(answer)}</div>"
        for question, answer in zip(notes["questions_asked"], notes["answers_given"], strict=True)
    )
    lines = _searches(notes["searches"])
    if notes["excluded_count"]:
        example = notes["excluded_titles"][0] if notes["excluded_titles"] else ""
        lines.append(
            f"{notes['excluded_count']} titles excluded" + (f", e.g. {example}" if example else "")
        )
    models = dict.fromkeys(call["model"] for call in notes["model_used"])
    lines.append(f"Model: {', '.join(models) or 'none called'}")
    searches = "".join(f"<div>{esc(line)}</div>" for line in lines)
    chosen = f"<div>{esc(currency_line(notes))}</div>" if notes.get("currency") else ""
    review = notes.get("plan_review")
    plan = "".join(f"<div>{esc(line)}</div>" for line in plan_lines(review)) if review else ""
    head = '<div><p class="tms-lbl" style="margin-bottom:8px">{}</p>{}</div>'
    return (
        '<div class="tms tms-notes">'
        + head.format("Questions asked", asked or "<div>None</div>")
        + (head.format("Currency", chosen) if chosen else "")
        + (head.format("Search plan", plan) if plan else "")
        + head.format("Searches", searches)
        + "</div>"
    )
