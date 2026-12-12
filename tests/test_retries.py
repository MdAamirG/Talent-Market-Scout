"""What gets searched: no level words in titles, a new title in each retry, a state as an area."""

import httpx
import pytest
from langchain_core.messages import AIMessage

from scout import recorder, relevance, tools
from scout.graph import build_graph
from scout.schemas import Broadening, SearchPlan
from tests.test_graph import CONFIG, assessment, search_call, use_script


@pytest.fixture
def sent(tmp_path, monkeypatch) -> list[dict]:
    """A live Adzuna that finds nothing, and the parameters of every request made to it."""
    requests: list[dict] = []

    def get(url, params=None, timeout=None):
        requests.append(dict(params))
        return httpx.Response(200, json={"count": 0, "results": []})

    monkeypatch.setattr(recorder, "FIXTURE_DIR", tmp_path)
    monkeypatch.setattr(recorder, "_run_ceiling", recorder.CALL_BUDGET)
    monkeypatch.setattr(tools.httpx, "get", get)
    monkeypatch.setenv("SCOUT_LIVE", "1")
    monkeypatch.setenv("ADZUNA_APP_ID", "id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    return requests


def rust_run(monkeypatch, titles: list[str], extra: list[str], **plan) -> dict:
    """One search per round, by a model that asks for the same senior title every time."""
    search = SearchPlan(title_variants=titles, where="kochi", country="in", **plan)
    ask = AIMessage(content="", tool_calls=[search_call(1, what="Senior Rust Developer")])
    suggestion = Broadening(extra_titles=extra, containing_state="Kerala")
    use_script(
        monkeypatch,
        [assessment(clear=True, role="Senior Rust Developer")],
        [ask] * 9,
        broadenings=[suggestion, suggestion],
        plan=search,
    )
    start = {"request": "Senior Rust Developer, Bangalore", "max_searches": 1}
    return build_graph().invoke(start, CONFIG)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Senior Rust Developer", ("Rust Developer", "senior")),
        ("Sr. Data Analyst", ("Data Analyst", "senior")),
        ("Data Analyst (Junior)", ("Data Analyst", "junior")),
        ("Lead Developer", ("Developer", "senior")),
        ("Mid-level Accountant", ("Accountant", "mid")),
        ("Team Lead", ("Team Lead", "")),
        ("Lead Generation Executive", ("Lead Generation Executive", "")),
        ("Senior", ("Senior", "")),
    ],
)
def test_level_words_are_split_from_a_title(title, expected):
    assert relevance.split_seniority(title) == expected


def test_the_level_is_stored_and_never_searched(monkeypatch, sent):
    result = rust_run(monkeypatch, ["Senior Rust Developer"], ["Sr Rust Engineer"])
    assert result["hiring_request"]["role"] == "Rust Developer"
    assert result["hiring_request"]["seniority"] == "senior"
    assert [p["title_only"] for p in sent] == ["Rust Developer", "Rust Engineer"]


def test_each_retry_searches_the_broadest_title_not_yet_tried(monkeypatch, sent):
    result = rust_run(
        monkeypatch, ["Rust Developer"], ["Rust Software Engineer", "Rust Programmer"]
    )
    assert [p["title_only"] for p in sent] == [
        "Rust Developer",
        "Rust Programmer",
        "Rust Software Engineer",
    ]
    assert recorder.calls_used() == 3
    assert result["brief"]["run_notes"]["fetch_attempts"] == 3


def test_with_no_new_title_an_empty_one_is_not_searched_again(monkeypatch, sent):
    result = rust_run(monkeypatch, ["Rust Developer"], [])
    notes = result["brief"]["run_notes"]
    assert len(sent) == recorder.calls_used() == 1
    assert (
        "Retry 1: every title had already found nothing, so none was searched."
        in (notes["widenings"])
    )
    assert result["brief"]["summary"].startswith("No data")


def test_a_state_is_searched_as_an_area_without_a_radius(monkeypatch, sent):
    rust_run(monkeypatch, ["Rust Developer"], ["Rust Engineer", "Rust Coder"], where_is_city=False)
    first, second, third = sent
    assert (first["location0"], first["location1"]) == ("India", "kochi")
    assert not {"where", "distance"} & set(first)
    assert "location1" not in third  # a state widens to the whole country, not to another state
