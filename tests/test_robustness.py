"""One test for each row of the failure table in docs/SPEC.md section 8, and the edge cases.

Skill extraction and summary failures are tested in test_graph.py and test_brief.py.
"""

import pytest
from langchain_core.messages import AIMessage
from langgraph.types import Command

from scout import fallbacks, llm, recorder, tools
from scout.graph import build_graph, recursion_limit
from scout.schemas import Broadening, ClarityAssessment, HiringRequest, Prose, SearchPlan
from tests.test_graph import CONFIG, SEARCH, assessment, search_call, turn, use_script

ADVERT = {
    "id": "1",
    "title": "Data Analyst",
    "description": "SQL",
    "company": {"display_name": "Acme"},
}


@pytest.fixture(autouse=True)
def saved_search(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "FIXTURE_DIR", tmp_path)
    monkeypatch.delenv("SCOUT_LIVE", raising=False)
    recorder.save("adzuna", SEARCH, {"count": 7, "results": [ADVERT]}, [])


class Broken:
    """A model chain in which every model fails."""

    def invoke(self, _messages, config=None):
        raise TimeoutError("secret detail")


def break_models(monkeypatch, *schemas, agent=False):
    """Make some structured calls, and optionally the search model, fail."""
    working = llm.structured
    monkeypatch.setattr(llm, "structured", lambda s: Broken() if s in schemas else working(s))
    if agent:
        monkeypatch.setattr(llm, "chat_with_tools", lambda _tools: Broken())


def run(request: str = "Data Analyst, Bangalore", **state) -> dict:
    return build_graph().invoke({"request": request} | state, CONFIG)


@pytest.mark.parametrize(
    ("request_text", "role", "location", "code"),
    [
        ("Data Analyst, Bangalore", "Data Analyst", "Bangalore", "in"),
        ("Manager, India", "Manager", "", "in"),
        ("Nurse, London", "Nurse", "London", "gb"),
        ("Data Analyst, Austin, TX, USA", "Data Analyst", "Austin", "us"),
        ("Data Analyst", "Data Analyst", "", "in"),
    ],
)
def test_request_is_split_without_a_model(request_text, role, location, code):
    parsed = fallbacks.split_request(request_text)
    assert (parsed.role, parsed.location, parsed.country_code) == (role, location, code)


def test_clarity_check_failing_reads_the_request_in_python(monkeypatch):
    use_script(monkeypatch, [], [turn(1, "data analyst")])
    break_models(monkeypatch, ClarityAssessment)
    result = run()
    notes = result["brief"]["run_notes"]
    assert "__interrupt__" not in result
    assert "role 'Data Analyst', place Bangalore, country code in" in notes["assumptions"][0]
    assert notes["headline_count"] == 7
    assert "secret detail" not in str(result["brief"])


def test_planning_failing_searches_the_role_as_asked(monkeypatch):
    use_script(monkeypatch, [assessment(clear=True)], [turn(1, "data analyst")])
    break_models(monkeypatch, SearchPlan)
    result = run()
    assert result["search_plan"]["title_variants"] == ["Data Analyst"]
    assert result["brief"]["run_notes"]["headline_count"] == 7
    assert "Planning failed" in result["brief"]["run_notes"]["fallbacks"][0]


def test_search_model_failing_makes_python_search_page_one(monkeypatch):
    use_script(monkeypatch, [assessment(clear=True)], [])
    break_models(monkeypatch, agent=True)
    result = run()
    notes = result["brief"]["run_notes"]
    assert notes["headline_count"] == 7 and notes["postings_analysed"] == 1
    assert "Python searched page 1 of 'data analyst'" in notes["fallbacks"][0]
    # Round one replays the saved search; rounds two and three are wider searches with none saved.
    assert len(notes["searches"]) == 1 and len(notes["replay_misses"]) == 2


def test_every_model_failing_still_gives_a_brief(monkeypatch):
    use_script(monkeypatch, [], [])
    monkeypatch.setattr(llm, "structured", lambda _schema: Broken())
    monkeypatch.setattr(llm, "chat_with_tools", lambda _tools: Broken())
    brief = run()["brief"]
    assert brief["run_notes"]["postings_analysed"] == 1
    assert brief["run_notes"]["keyword_fallback_postings"] == 1
    assert brief["recommendations"]["job_title"] == "Data Analyst"
    assert brief["hiring_outlook"]["label"] and brief["summary"]


def kochi_advert(number: int, city: str) -> dict:
    return {
        "id": str(number),
        "title": "Rust Developer",
        "company": {"display_name": f"Company {number}"},
        "location": {"display_name": f"{city}, Kerala", "area": ["India", "Kerala", city]},
    }


def test_niche_role_widens_to_the_state_even_without_a_model_to_name_it(monkeypatch):
    """Rust developer, Kochi: too few twice, so the brief covers Kerala at Low confidence."""
    search = SEARCH | {"title_only": "rust developer", "where": "kochi"}
    one = {"count": 1, "results": [kochi_advert(1, "Kochi")]}
    recorder.save("adzuna", search, one, [])
    recorder.save("adzuna", search | {"max_days_old": 90}, one, [])
    kerala = {key: value for key, value in search.items() if key != "distance"}
    kerala |= {"where": "", "max_days_old": 90, "location0": "India"}
    wider = [kochi_advert(n, "Thiruvananthapuram") for n in (2, 3)]
    recorder.save("adzuna", kerala | {"location1": "Kerala"}, {"count": 2, "results": wider}, [])

    asked = ClarityAssessment(
        request=HiringRequest(role="Rust Developer", location="Kochi", country_code="in"),
        is_clear=True,
    )
    use_script(monkeypatch, [asked], [], where="kochi")
    monkeypatch.setattr(llm, "chat_with_tools", lambda _tools: Broken())
    break_models(monkeypatch, SearchPlan, Broadening)
    result = run("Rust developer, Kochi")

    notes = result["brief"]["run_notes"]
    assert notes["widenings"] == [
        "Retry 1: no new titles; posting age 30 -> 90 days.",
        "Retry 2: no new titles; widened Kochi to Kerala.",
    ]
    assert notes["postings_analysed"] == 3
    assert {i["confidence"] for i in result["brief"]["insights"]} == {"Low"}
    assert result["brief"]["insights"][0]["area"] == "Kerala"


@pytest.mark.parametrize("request_text", ["", ", India", "123, Bangalore"])
def test_no_usable_role_stops_with_a_message(monkeypatch, request_text):
    use_script(monkeypatch, [], [])
    break_models(monkeypatch, ClarityAssessment)
    result = run(request_text)
    assert "could not find a job role" in result["stop_reason"]
    assert "brief" not in result and "search_plan" not in result


def test_vague_request_with_a_failing_model_on_the_second_pass(monkeypatch):
    """Manager, India: the model asks, then fails; the run goes on and says the answer was lost."""
    vague = assessment(clear=False, role="Manager")
    use_script(monkeypatch, [vague], [])
    graph = build_graph()
    graph.invoke({"request": "Manager, India"}, CONFIG)
    break_models(monkeypatch, ClarityAssessment)
    result = graph.invoke(Command(resume=["Sales manager"]), CONFIG)
    assert result["hiring_request"]["role"] == "Manager"
    assert "were not applied" in result["assumptions"][1]
    assert result["brief"]


def test_jobs_api_down_stops_after_two_failures_and_says_no_data(monkeypatch):
    sent = []

    def down(params, app_id, app_key):
        sent.append(params["title_only"])
        raise tools.SearchFailed("Adzuna returned HTTP 503")

    monkeypatch.setenv("SCOUT_LIVE", "1")
    monkeypatch.setenv("ADZUNA_APP_ID", "id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    monkeypatch.setattr(tools, "_call_adzuna", down)
    calls = [search_call(n, what=f"role {n}") for n in range(4)]
    use_script(monkeypatch, [assessment(clear=True)], [AIMessage(content="", tool_calls=calls)])
    result = run()

    assert sent == ["role 0", "role 1"]  # the other two, and any retry round, are not tried
    assert result["brief"]["summary"].startswith("No data")
    assert result["brief"]["run_notes"]["fetch_attempts"] == 1
    assert (
        result["brief"]["run_notes"]["errors"][-1] == "Searching stopped after 2 failed searches."
    )


@pytest.mark.parametrize("refused_by", ["--max-calls", "ledger"])
def test_a_search_refused_by_the_call_limit_is_not_a_failure(monkeypatch, refused_by):
    class Response:
        status_code = 200

        def json(self):
            return {"count": 5, "results": [ADVERT]}

    monkeypatch.setenv("SCOUT_LIVE", "1")
    monkeypatch.setenv("ADZUNA_APP_ID", "id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key")
    monkeypatch.setattr(tools.httpx, "get", lambda *args, **kwargs: Response())
    monkeypatch.setattr(recorder, "_run_ceiling", recorder.CALL_BUDGET)  # restored afterwards
    if refused_by == "--max-calls":
        recorder.cap_this_run(1)
        sent = 1
    else:
        for _ in range(recorder.CALL_BUDGET):
            recorder.spend_call("adzuna", {})
        sent = 0
    calls = [search_call(n, what=f"role {n}") for n in range(4)]
    use_script(monkeypatch, [assessment(clear=True)], [AIMessage(content="", tool_calls=calls)])
    result = run()

    notes = result["brief"]["run_notes"]
    assert result["search_failures"] == 0 and notes["errors"] == []
    assert len(notes["searches"]) == sent
    assert len(notes["searches_not_run"]) == 5 - sent  # and the planned title, in a retry
    assert notes["fetch_attempts"] == 3  # unlike an outage, saved searches could still answer


def test_a_large_target_does_not_hit_the_recursion_limit(monkeypatch):
    """1,000 postings allows 21 searches a round, more steps than a fixed limit of 80."""
    turns = [turn(n, f"role {n}") for n in range(63)]
    broadenings = [Broadening(extra_titles=[])] * 2
    use_script(monkeypatch, [assessment(clear=True)], turns, broadenings)
    config = CONFIG | {"recursion_limit": recursion_limit(1000)}
    state = {"request": "Data Analyst, Bangalore", "target_n": 1000}
    result = build_graph().invoke(state, config)
    assert result["brief"]["run_notes"]["fetch_attempts"] == 3


def test_prose_is_not_requested_when_there_are_no_postings(monkeypatch):
    use_script(monkeypatch, [assessment(clear=True)], [])
    break_models(monkeypatch, Prose)
    brief = run()["brief"]
    assert brief["run_notes"]["postings_analysed"] == 0 and brief["run_notes"]["fallbacks"] == []
