"""Insights, the model's prose and the Markdown. No model and no network."""

import json
from pathlib import Path

import pytest

from scout import insights, llm, metrics, recorder, relevance
from scout.nodes.brief import write_brief
from scout.render import to_markdown
from scout.schemas import MarketBrief, Prose
from scout.tools import to_posting

SAMPLE = Path(__file__).parents[1] / "samples/clear_data-analyst_bangalore/brief.json"

CAPTURED = "2026-12-12T10:00:00+00:00"


def posting(number: int, city: str = "Bangalore", salary: float | None = None, **fields) -> dict:
    base = {
        "source": "adzuna",
        "id": str(number),
        "title": "Data Analyst",
        "company": f"Company {number}",
        "location": city,
        "area": ["India", "Karnataka", city],
        "description": "SQL",
        "created": "2026-12-10T00:00:00Z",
        "salary_min": salary,
        "salary_max": salary,
        "salary_is_predicted": False,
        "url": f"https://example.test/{number}?utm_source=REDACTED",
        "search_area": "within 30 km of Bangalore",
        "original_area": True,  # found by the search for the place asked for
    }
    return base | fields


def statewide(number: int, city: str = "Mysore") -> dict:
    """A posting that only the search widened to the state returned."""
    return posting(number, city, search_area="Karnataka", original_area=False)


def state(postings: list[dict], **fields) -> dict:
    records = [
        {"id": p["id"], "skills": ["SQL"], "rejected": [], "seniority": "senior", "method": "model"}
        for p in postings
    ]
    base = {
        "postings": postings,
        "batch_results": records,
        "hiring_request": {"role": "Data Analyst", "location": "Bangalore", "country_code": "in"},
        "search_plan": {
            "title_variants": ["data analyst"],
            "where": "bangalore",
            "state": "",
            "radius_km": 30,
            "country": "in",
            "max_days_old": 30,
        },
        "headline_count": 600,
        "total_counts": [],
        "captured_at": CAPTURED,
        "fetch_attempts": 1,
        "clarification_qa": [],
        "assumptions": [],
        "target_n": 100,
        "excluded_count": 0,
        "excluded_titles": [],
    }
    return base | fields


def by_dimension(metrics: dict) -> dict:
    return {i["dimension"]: i for i in metrics["insights"]}


def test_five_insights_each_traceable_to_postings():
    postings = [posting(n, salary=600_000 + n * 10_000) for n in range(40)]
    result = insights.build(state(postings))
    found = by_dimension(result)
    assert list(found) == ["demand", "pay", "skills", "employers", "recency"]
    for insight in found.values():
        assert insight["n_postings"] == len(insight["evidence_ids"]) > 0
        assert set(insight["evidence_ids"]) <= {p["id"] for p in postings}
    assert found["pay"]["confidence"] == "High"
    assert found["skills"]["confidence"] == "Medium"  # one level down for short snippets
    assert result["recommendations"]["top_skills"] == ["SQL"]
    assert result["recommendations"]["salary_band"]["text"] == "₹7.0 lakh to ₹8.9 lakh a year"
    assert result["outlook"]["label"] == "Hard to fill"


def test_thin_pay_lists_figures_instead_of_a_band():
    postings = [posting(n, salary=600_000 if n < 2 else None) for n in range(12)]
    result = insights.build(state(postings))
    band = result["recommendations"]["salary_band"]
    assert band["p25"] is None
    assert "not enough disclosed pay" in band["text"] and "(posting 0)" in band["text"]
    assert result["notes"]["pay_note"].startswith("Pay is thin: only 2")


def test_small_city_uses_the_wider_area_one_level_lower():
    postings = [posting(n) for n in range(3)] + [statewide(n) for n in range(3, 33)]
    widened = state(postings)
    widened["search_plan"] |= {"where": "", "state": "Karnataka"}
    result = insights.build(widened)
    employer = by_dimension(result)["employers"]
    assert employer["area"] == "Karnataka" and employer["confidence"] == "Medium"
    assert result["notes"]["postings_outside_place"] == 30


def test_widened_search_names_the_wider_area_for_demand_and_outlook():
    postings = [posting(n) for n in range(3)] + [statewide(n) for n in range(3, 33)]
    widened = state(postings, fetch_attempts=3)
    widened["search_plan"] |= {"where": "", "state": "Karnataka"}
    result = insights.build(widened)
    demand = by_dimension(result)["demand"]
    assert demand["area"] == "Karnataka"
    assert demand["confidence"] == "Medium"  # 33 postings would be High
    assert "3 of them within 30 km of Bangalore" in demand["text"]
    assert result["outlook"]["confidence"] == "Medium"


def test_outlook_confidence_comes_from_the_postings_behind_its_signals():
    postings = [posting(n) for n in range(6)] + [statewide(n) for n in range(6, 36)]
    result = insights.build(state(postings))
    found = by_dimension(result)
    assert found["employers"]["n_postings"] == found["recency"]["n_postings"] == 6
    assert result["outlook"]["confidence"] == found["recency"]["confidence"] == "Low"


@pytest.mark.parametrize(
    ("title", "level"),
    [
        ("Sr. Data Analyst", "senior"),
        ("Data Analyst -Technical Lead", "senior"),
        ("Junior Data Analyst", "junior"),
        ("Data Analyst", "unstated"),
        ("Lead Generation Executive", "unstated"),
        ("Junior/Senior Data Analyst", "unstated"),
    ],
)
def test_seniority_is_read_from_the_title(title, level):
    assert relevance.title_seniority(title) == level


@pytest.mark.parametrize("outside", [0, 2, 30])  # which decides the label each insight gets
def test_a_city_brief_says_how_far_the_search_reached(monkeypatch, outside):
    monkeypatch.setattr(llm, "structured", lambda schema: Writer("Fine."))
    postings = [posting(n, salary=600_000 if n < 7 else None) for n in range(35)]
    postings += [statewide(n) for n in range(35, 35 + outside)]
    data = state(postings)
    data["metrics"] = insights.build(data)
    brief = write_brief(data)["brief"]
    text = to_markdown(brief, postings, "Data Analyst")

    assert brief["run_notes"]["search_area"] == "within 30 km of Bangalore"
    assert "Search area: within 30 km of Bangalore" in text
    assert "'data analyst' within 30 km of Bangalore" in brief["insights"][0]["text"]
    assert "in within" not in text


def test_a_country_brief_has_no_radius():
    data = state([posting(n) for n in range(10)])
    data["hiring_request"]["location"] = ""
    data["search_plan"] |= {"where": "", "radius_km": 0}
    result = insights.build(data)
    assert result["place"] == "India"
    assert not any("km of" in insight["text"] for insight in result["insights"])


def test_the_first_search_counts_as_the_requested_place_whatever_town_it_names():
    """A radius reaches neighbouring towns, so their adverts are part of the answer."""
    towns = ["Bangalore"] * 28 + ["Whitefield"] * 62
    postings = [posting(n, town, salary=600_000) for n, town in enumerate(towns)]
    result = insights.build(state(postings))
    for insight in result["insights"]:
        assert (insight["area"], insight["n_postings"]) == ("within 30 km of Bangalore", 90)
        assert "of them" not in insight["text"]
    assert result["notes"]["postings_outside_place"] == 0


def test_a_widened_search_that_never_ran_labels_nothing():
    """The plan says Karnataka, but the call limit stopped the search: nothing came from there."""
    postings = [posting(n) for n in range(3)]
    planned = state(postings, fetch_attempts=3)
    planned["search_plan"] |= {"where": "", "state": "Karnataka"}
    result = insights.build(planned)
    assert {i["area"] for i in result["insights"]} == {"within 30 km of Bangalore"}
    assert result["recommendations"]["salary_band"]["area"] == "within 30 km of Bangalore"
    assert not any("Karnataka" in i["text"] for i in result["insights"])


@pytest.mark.parametrize(
    ("headline", "senior", "expected"),
    [
        (459, 10, "459 postings match the main title (1 pt)"),
        (600, 0, "too few titles state a level to score seniority (0 pt)"),
        (None, 10, "the total match count is unavailable (0 pt)"),
    ],
)
def test_the_outlook_reason_spells_out_the_score(headline, senior, expected):
    titles = ["Senior Data Analyst"] * senior + ["Data Analyst"] * (10 - senior)
    postings = [posting(n, title=title) for n, title in enumerate(titles)]
    outlook = insights.build(state(postings, headline_count=headline))["outlook"]
    assert expected in outlook["reason"]
    assert outlook["reason"].startswith(f"{outlook['label']}: score {outlook['points']} of 5")
    assert sum(outlook["breakdown"].values()) == outlook["points"]
    assert outlook["reason"].count(" pt)") == 4


@pytest.mark.parametrize(
    ("reworded", "kept"),
    [
        (lambda r: r.replace("match the main title", "carry the title"), True),
        (lambda r: r.replace("Hard to fill", "Favourable"), False),  # wrong label
        (lambda r: r + " The market is competitive.", False),  # a second label
        (lambda r: r.replace("(2 pt)", "(1 pt)"), False),  # changed points
        (lambda r: "Hard to fill: demand is strong, with 600 postings.", False),  # no score
    ],
)
def test_a_reworded_reason_must_keep_the_label_and_the_numbers(monkeypatch, reworded, kept):
    data = state([posting(n) for n in range(40)])
    data["metrics"] = insights.build(data)
    template = data["metrics"]["outlook"]["reason"]
    writer = Writer("Fine.", "Fine.", reason=reworded(template))
    monkeypatch.setattr(llm, "structured", lambda schema: writer)
    brief = write_brief(data)["brief"]
    assert brief["hiring_outlook"]["reason"] == (reworded(template) if kept else template)
    assert brief["summary"] == "Fine."  # a bad reason does not throw the summary away


def test_no_postings_gives_a_brief_that_says_so(monkeypatch):
    monkeypatch.setattr(llm, "structured", lambda schema: pytest.fail("no model call expected"))
    empty = state([], headline_count=None, captured_at="")
    empty["metrics"] = insights.build(empty)
    brief = write_brief(empty)["brief"]
    assert brief["summary"].startswith("No data")
    assert brief["insights"] == []
    assert brief["hiring_outlook"]["label"] == "Competitive"
    assert brief["hiring_outlook"]["confidence"] == "Low"
    assert "No data." in to_markdown(brief, [], "Data Analyst, Bangalore")


class Writer:
    """Writes the queued summaries, and repeats the outlook reason unless given another."""

    def __init__(self, *summaries, reason: str = ""):
        self.summaries = list(summaries)
        self.reason = reason
        self.calls = 0

    def invoke(self, messages, config=None):
        self.calls += 1
        given = messages[-1][1].split("Outlook reason to reword: ")[1]
        return Prose(summary=self.summaries.pop(0), outlook_reason=self.reason or given)


@pytest.mark.parametrize(
    ("summaries", "expected_calls", "kept"),
    [
        (["There are 600 postings."], 1, "There are 600 postings."),
        (["There are 999 postings.", "There are 600 postings."], 2, "There are 600 postings."),
        (["999 openings.", "998 openings."], 2, None),  # falls back to the template
    ],
)
def test_prose_may_only_use_computed_numbers(monkeypatch, summaries, expected_calls, kept):
    writer = Writer(*summaries)
    monkeypatch.setattr(llm, "structured", lambda schema: writer)
    data = state([posting(n) for n in range(40)])
    data["metrics"] = insights.build(data)
    brief = write_brief(data)["brief"]
    MarketBrief.model_validate(brief)
    assert writer.calls == expected_calls
    if kept:
        assert brief["summary"] == kept
    else:
        assert "999" not in brief["summary"] and "40 relevant postings" in brief["summary"]
        assert "summary did not match" in brief["run_notes"]["fallbacks"][0]


def test_summary_falls_back_to_a_template_when_every_model_fails(monkeypatch):
    class Broken:
        def invoke(self, _messages, config=None):
            raise TimeoutError("secret detail")

    monkeypatch.setattr(llm, "structured", lambda schema: Broken())
    data = state([posting(n) for n in range(40)])
    data["metrics"] = insights.build(data)
    brief = write_brief(data)["brief"]
    assert brief["summary"].startswith("40 relevant postings were analysed")
    assert "score 4 of 5" in brief["hiring_outlook"]["reason"]
    assert "TimeoutError" in brief["run_notes"]["fallbacks"][0]
    assert "secret detail" not in str(brief)


def test_markdown_links_five_postings_without_query_strings(monkeypatch):
    monkeypatch.setattr(llm, "structured", lambda schema: Writer("Fine."))
    postings = [posting(n) for n in range(8)]
    data = state(postings)
    data["metrics"] = insights.build(data)
    text = to_markdown(write_brief(data)["brief"], postings, "Data Analyst, Bangalore")
    assert "[0](https://example.test/0), " in text
    assert "utm_source" not in text
    assert "and 3 more in brief.json" in text
    assert "## Run notes" in text


def recorded_bangalore() -> tuple[list[dict], int, str]:
    """(relevant postings, headline count, capture time) from the clear sample's two pages."""
    search = {
        "title_only": "data analyst",
        "where": "bangalore",
        "distance": 30,
        "country": "in",
        "page": 1,
        "max_days_old": 30,
        "results_per_page": 50,
    }
    records = [recorder.load("adzuna", search | {"page": page}) for page in (1, 2)]
    found = [to_posting(item).model_dump() for r in records for item in r["response"]["results"]]
    postings, _ = relevance.split_relevant(relevance.dedupe(found), ["Data Analyst"])
    postings = [p | {"original_area": True} for p in postings]
    return postings, records[0]["response"]["count"], max(r["captured_at"] for r in records)


def test_the_same_fixtures_give_the_same_outlook_twice():
    """The model's level tags sat either side of the half that scores, from one run to the next."""
    postings, headline, captured_at = recorded_bangalore()
    half = (len(postings) + 1) // 2
    outlooks = []
    for tagged, scored_before in ((half - 1, False), (half, True)):
        levels = ["senior"] * tagged + ["unstated"] * (len(postings) - tagged)
        assert (metrics.senior_share(levels) is not None) is scored_before  # the two runs differ
        data = state(postings, headline_count=headline, captured_at=captured_at)
        for record, level in zip(data["batch_results"], levels, strict=True):
            record["seniority"] = level
        outlooks.append(insights.build(data)["outlook"])

    assert outlooks[0] == outlooks[1]
    sample = json.loads(SAMPLE.read_text())["hiring_outlook"]
    assert (outlooks[0]["label"], outlooks[0]["confidence"]) == (
        sample["label"],
        sample["confidence"],
    )


def test_the_level_asked_for_is_shown_with_the_pay_and_changes_nothing_else():
    data = state([posting(n, salary=600_000) for n in range(10)])
    plain = insights.build(data)
    data["hiring_request"]["seniority"] = "senior"
    asked = insights.build(data)
    pay_line = asked["insights"][1]["text"]
    assert "Levels among them: 10 senior (senior was asked for)" in pay_line
    assert (asked["outlook"], asked["recommendations"]) == (
        plain["outlook"],
        plain["recommendations"],
    )
