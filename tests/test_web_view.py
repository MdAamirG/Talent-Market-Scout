"""The web page's HTML: untrusted text is escaped, missing data says so, and text is readable."""

import re
from pathlib import Path

import pytest

from scout import insights, llm, web_view
from scout.nodes import brief as brief_node
from scout.nodes.brief import write_brief
from tests.test_brief import Writer, posting, state

STYLE = Path(web_view.__file__).with_name("web_style.css").read_text()
HOSTILE = "<script>alert(1)</script>"


def finished(monkeypatch, postings: list[dict], **fields) -> dict:
    """A finished run's state, as app.py receives it."""
    monkeypatch.setattr(llm, "structured", lambda schema: Writer(f"Fine. {HOSTILE}"))
    data = state(postings, **fields)
    data["metrics"] = insights.build(data)
    return data | write_brief(data)


def page(result: dict) -> str:
    brief = result["brief"]
    return (
        web_view.title(brief)
        + web_view.summary(result)
        + web_view.dashboard(result)
        + web_view.run_notes(brief["run_notes"])
    )


def test_text_from_postings_the_model_and_the_user_is_escaped(monkeypatch):
    postings = [posting(n, company=HOSTILE, description="SQL") for n in range(6)]
    result = finished(
        monkeypatch,
        postings,
        clarification_qa=[{"question": HOSTILE, "answer": HOSTILE}],
        excluded_count=1,
        excluded_titles=[HOSTILE],
    )
    html = page(result) + web_view.pause_heading(HOSTILE) + web_view.waiting_request(HOSTILE)
    assert "<script" not in html
    assert "&lt;script&gt;" in html


def test_no_postings_says_not_enough_data_and_draws_no_score(monkeypatch):
    html = page(finished(monkeypatch, [], headline_count=None, captured_at=""))
    assert "Not enough data" in html
    assert "/ 5" not in html
    assert "Outlook: not assessed" in html and "Outlook: Competitive" not in html


def test_too_few_salaries_give_no_band(monkeypatch):
    postings = [posting(n, salary=600_000 if n < 3 else None) for n in range(12)]
    html = page(finished(monkeypatch, postings))
    assert "3 disclosed salaries, and a band needs 5" in html
    assert "P25" not in html


def test_a_band_is_placed_between_the_lowest_and_highest_salary(monkeypatch):
    postings = [posting(n, salary=500_000 + n * 100_000) for n in range(5)]  # 5 to 9 lakh
    html = page(finished(monkeypatch, postings))
    assert "left:25.0%;width:50.0%" in html  # P25 6 lakh to P75 8 lakh
    assert "Median ₹7.0L" in html


def test_searches_are_shown_one_line_each_with_their_pages():
    line = "title_only='Data Analyst', where='Austin', distance=30, country='us', page={}, "
    searches = [line.format(n) + "max_days_old=30" for n in (1, 2, 3)]
    wider = "title_only='Rust Developer', where='', location0='India', location1='Kerala', "
    searches.append(wider + "country='in', page=1, max_days_old=90")
    assert web_view._searches(searches) == [
        "Data Analyst, 30 km of Austin, pages 1–3",
        "Rust Developer, Kerala, last 90 days, page 1",
    ]


@pytest.mark.parametrize(
    ("typed", "advertised", "shown"),
    [
        ("software engineer", "Software Engineer", "Software Engineer"),
        ("software engineer", "software engineer", "Software Engineer"),
        ("rust developer", None, "Rust Developer"),  # no postings: only the typed role is left
        ("head of iOS and SAP", None, "Head of iOS and SAP"),
    ],
)
def test_the_title_and_the_summary_prompt_capitalise_the_role(
    monkeypatch, typed, advertised, shown
):
    postings = [posting(n, title=advertised) for n in range(6)] if advertised else []
    request = {"role": typed, "location": "Bangalore", "country_code": "in"}
    result = finished(monkeypatch, postings, hiring_request=request)
    assert result["brief"]["recommendations"]["job_title"] == shown
    assert f'<h1 class="tms-title">{shown} ' in web_view.title(result["brief"])
    facts = brief_node._facts(result, result["metrics"])
    assert facts.splitlines()[0] == f"Role: {shown}"
    if not postings:  # the template summary, used when no model is called
        assert f"retrieved for {shown} " in result["brief"]["summary"]


def contrast(first: str, second: str) -> float:
    """WCAG contrast ratio of two #RRGGBB colours."""

    def luminance(colour: str) -> float:
        parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize(
    ("text", "background"),
    [(ink, back) for back, ink in web_view.BADGES.values()]
    + [("#5B6472", "#FFFFFF"), ("#5B6472", "#F6F7F9"), ("#636D7C", "#FFFFFF")]
    + [("#1D3FC4", "#EEF3FF"), ("#1E2A4A", "#C9D7FF"), ("#FFFFFF", "#2E5BFF")],
)
def test_text_contrast_is_at_least_4_5_to_1(text, background):
    assert contrast(text, background) >= 4.5


def test_the_muted_colours_are_the_ones_the_page_uses():
    used = set(re.findall(r"#[0-9A-F]{6}", STYLE + Path(web_view.__file__).read_text()))
    assert {"#5B6472", "#636D7C", "#1D3FC4", "#1E2A4A", "#C9D7FF"} <= used
