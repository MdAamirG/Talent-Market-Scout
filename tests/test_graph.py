"""The graph with a scripted model: pause and resume, skipping the pause, and the search cap."""

import pytest
from langchain_core.messages import AIMessage
from langgraph.types import Command

from scout import llm, recorder
from scout.graph import build_graph
from scout.schemas import ClarityAssessment, HiringRequest, SearchPlan

CONFIG = {"configurable": {"thread_id": "test"}, "recursion_limit": 40}
ITEM = {"id": "1", "title": "Data Analyst", "company": {"display_name": "Acme"}}
SEARCH = {
    "what": "data analyst",
    "where": "bangalore",
    "country": "in",
    "page": 1,
    "max_days_old": 30,
    "results_per_page": 50,
}


@pytest.fixture(autouse=True)
def saved_search(tmp_path, monkeypatch):
    """One saved response, so the graph runs without any network or Adzuna key."""
    monkeypatch.setattr(recorder, "FIXTURE_DIR", tmp_path)
    monkeypatch.delenv("SCOUT_LIVE", raising=False)
    recorder.save("adzuna", SEARCH, {"count": 7, "results": [ITEM, ITEM]}, [])


class Script:
    """Stands in for a model: returns the queued replies in order."""

    def __init__(self, *replies):
        self.replies = list(replies)

    def invoke(self, _messages):
        return self.replies.pop(0)


def assessment(clear: bool, role: str = "Data Analyst") -> ClarityAssessment:
    return ClarityAssessment(
        request=HiringRequest(role=role, location="Bangalore", country_code="in"),
        is_clear=clear,
        questions=[] if clear else ["What kind of manager?"],
    )


def search_call(number: int, what: str = "data analyst") -> dict:
    args = {"what": what, "where": "bangalore"}
    return {"name": "search_jobs", "args": args, "id": f"call-{number}"}


def use_script(monkeypatch, assessments: list, agent_turns: list) -> None:
    plan = SearchPlan(title_variants=["data analyst"], where="bangalore", country="in")
    structured = {ClarityAssessment: Script(*assessments), SearchPlan: Script(plan)}
    agent = Script(*agent_turns)
    monkeypatch.setattr(llm, "structured", lambda schema: structured[schema])
    monkeypatch.setattr(llm, "chat_with_tools", lambda tools: agent)


def done() -> AIMessage:
    return AIMessage(content="done")


def test_clear_request_skips_the_pause(monkeypatch):
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, [assessment(clear=True)], turns)
    result = build_graph().invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    notes = result["brief"]["run_notes"]
    assert "__interrupt__" not in result
    assert notes["postings_analysed"] == 1  # the duplicate advert is removed
    assert notes["total_available"] == 7


def test_unclear_request_pauses_and_resumes_on_the_same_thread(monkeypatch):
    use_script(monkeypatch, [assessment(clear=False), assessment(clear=True)], [done()])
    graph = build_graph()
    paused = graph.invoke({"request": "Manager, India"}, CONFIG)
    assert paused["__interrupt__"][0].value["questions"] == ["What kind of manager?"]

    result = graph.invoke(Command(resume=["Sales manager"]), CONFIG)
    assert result["brief"]["run_notes"]["answers_given"] == ["Sales manager"]


def test_at_most_two_rounds_then_proceed_with_assumptions(monkeypatch):
    vague = [assessment(clear=False, role="") for _ in range(3)]
    use_script(monkeypatch, vague, [done()])
    graph = build_graph()
    graph.invoke({"request": "Manager, India"}, CONFIG)
    second = graph.invoke(Command(resume=["idk"]), CONFIG)
    assert "__interrupt__" in second
    result = graph.invoke(Command(resume=["anything"]), CONFIG)
    assert "__interrupt__" not in result
    assert "No role was given" in result["brief"]["run_notes"]["assumptions"][0]


def test_search_cap_and_replay_misses(monkeypatch):
    calls = [search_call(n, what=f"role {n}") for n in range(8)]
    use_script(monkeypatch, [assessment(clear=True)], [AIMessage(content="", tool_calls=calls)])
    result = build_graph().invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    notes = result["brief"]["run_notes"]
    assert len(notes["replay_misses"]) == 6
    assert notes["postings_analysed"] == 0
    assert result["brief"]["summary"].startswith("No data")
