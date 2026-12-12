"""The graph with a scripted model: pause and resume, skipping the pause, and the search cap."""

import json

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langgraph.types import Command

from scout import llm, recorder
from scout.graph import build_graph
from scout.nodes.analyse import analyse_batch
from scout.nodes.fetch import search_cap, settle_place, widen
from scout.schemas import (
    BatchResult,
    Broadening,
    ClarityAssessment,
    HiringRequest,
    PostingExtraction,
    Prose,
    SearchPlan,
)

CONFIG = {"configurable": {"thread_id": "test"}, "recursion_limit": 40}
ITEM = {"id": "1", "title": "Data Analyst", "company": {"display_name": "Acme"}}
SEARCH = {
    "title_only": "data analyst",
    "where": "bangalore",
    "country": "in",
    "page": 1,
    "max_days_old": 30,
    "results_per_page": 50,
    "distance": 30,
}
# A country or state search has no centre, so no radius.
NO_RADIUS = {key: value for key, value in SEARCH.items() if key != "distance"}


@pytest.fixture(autouse=True)
def saved_search(tmp_path, monkeypatch):
    """One saved response, so the graph runs without any network or Adzuna key."""
    monkeypatch.setattr(recorder, "FIXTURE_DIR", tmp_path)
    monkeypatch.delenv("SCOUT_LIVE", raising=False)
    recorder.save("adzuna", SEARCH, {"count": 7, "results": [ITEM, ITEM]}, [])


def report(config) -> None:
    """Tell the model log that a model called 'scripted' answered, as a real model would."""
    message = AIMessage(content="", response_metadata={"model_name": "scripted"})
    result = LLMResult(generations=[[ChatGeneration(message=message)]])
    for callback in (config or {}).get("callbacks", []):
        callback.on_llm_end(result)


class Script:
    """Stands in for a model: returns the queued replies in order, then the default."""

    def __init__(self, *replies, default=None):
        self.replies = list(replies)
        self.default = default

    def invoke(self, _messages, config=None):
        report(config)
        return self.replies.pop(0) if self.replies else self.default


class Extractor:
    """Answers any batch with SQL for every advert, and remembers the batch sizes."""

    def __init__(self):
        self.sizes: list[int] = []

    def invoke(self, messages, config=None):
        report(config)
        ids = [json.loads(line)["id"] for line in messages[-1][1].splitlines()]
        self.sizes.append(len(ids))
        return BatchResult(postings=[PostingExtraction(id=i, skills=["SQL"]) for i in ids])


def assessment(clear: bool, role: str = "Data Analyst") -> ClarityAssessment:
    return ClarityAssessment(
        request=HiringRequest(role=role, location="Bangalore", country_code="in"),
        is_clear=clear,
        questions=[] if clear else ["What kind of manager?"],
    )


def search_call(number: int, what: str = "data analyst") -> dict:
    args = {"title": what, "where": "bangalore"}
    return {"name": "search_jobs", "args": args, "id": f"call-{number}"}


def use_script(
    monkeypatch, assessments: list, agent_turns: list, broadenings=(), where="bangalore", plan=None
) -> Extractor:
    extractor = Extractor()
    # Upper case on purpose: a real model has returned "IN".
    plan = plan or SearchPlan(title_variants=["data analyst"], where=where, country="IN")
    structured = {
        ClarityAssessment: Script(*assessments),
        SearchPlan: Script(plan),
        Broadening: Script(*broadenings, default=Broadening(extra_titles=[])),
        BatchResult: extractor,
        Prose: Script(default=Prose(summary="A summary.", outlook_reason="A reason.")),
    }
    agent = Script(*agent_turns, default=done())
    monkeypatch.setattr(llm, "structured", lambda schema: structured[schema])
    monkeypatch.setattr(llm, "chat_with_tools", lambda tools: agent)
    return extractor


def done() -> AIMessage:
    return AIMessage(content="done")


def test_clear_request_skips_the_pause(monkeypatch):
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, [assessment(clear=True)], turns)
    result = build_graph().invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    notes = result["brief"]["run_notes"]
    assert "__interrupt__" not in result
    assert notes["postings_analysed"] == 1  # the duplicate advert is removed
    assert notes["headline_count"] == 7
    assert notes["target_n"] == 100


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
    assert len(notes["replay_misses"]) == 5  # the cap of 4, then a retry tries the planned title
    assert notes["fetch_attempts"] == 3  # two retries, then it gives up
    assert notes["postings_analysed"] == 0
    assert result["brief"]["summary"].startswith("No data")


@pytest.mark.parametrize(
    ("target", "lowered", "cap"), [(100, None, 4), (200, None, 4), (250, None, 6), (250, 2, 2)]
)
def test_search_cap(target, lowered, cap):
    assert search_cap(target, lowered) == cap


def test_round_stops_at_the_target_and_first_search_is_unfiltered(monkeypatch):
    adverts = [
        {"id": str(n), "title": "Data Analyst", "company": {"display_name": f"Company {n}"}}
        for n in range(30)
    ]
    recorder.save("adzuna", SEARCH, {"count": 900, "results": adverts}, [])
    first = search_call(1)
    first["args"] |= {"what_exclude": "intern", "category": "it-jobs"}
    turn = AIMessage(content="", tool_calls=[first, search_call(2, what="mis executive")])
    use_script(monkeypatch, [assessment(clear=True)], [turn])

    state = {"request": "Data Analyst, Bangalore", "target_n": 30}
    notes = build_graph().invoke(state, CONFIG)["brief"]["run_notes"]
    assert notes["headline_count"] == 900  # the filters were removed, so the saved search matched
    assert notes["postings_analysed"] == 30
    assert len(notes["searches"]) == 1 and notes["replay_misses"] == []  # the second was skipped
    assert notes["fetch_attempts"] == 1 and notes["widenings"] == []  # enough, so no retry


def turn(number: int, title: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[search_call(number, what=title)])


def test_each_retry_pulls_its_own_lever(monkeypatch):
    older = SEARCH | {"title_only": "mis executive", "max_days_old": 90}
    widened = NO_RADIUS | {"where": "", "max_days_old": 90}
    widened |= {"location0": "India", "location1": "Karnataka"}
    for number, params in ((2, older), (3, widened)):
        advert = {
            "id": str(number),
            "title": "MIS Executive",
            "company": {"display_name": f"C{number}"},
        }
        recorder.save("adzuna", params, {"count": number, "results": [advert]}, [])

    # The model keeps asking for Bangalore; Python sets the place and age from the plan.
    turns = [turn(1, "data analyst"), done(), turn(2, "mis executive"), done()]
    turns += [turn(3, "data analyst"), done()]
    broadenings = [
        Broadening(extra_titles=["MIS Executive", "Data Analyst"]),
        Broadening(extra_titles=[], containing_state="Karnataka"),
    ]
    use_script(monkeypatch, [assessment(clear=True)], turns, broadenings)
    result = build_graph().invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    notes = result["brief"]["run_notes"]

    assert notes["widenings"] == [
        "Retry 1: added titles MIS Executive; posting age 30 -> 90 days.",
        "Retry 2: no new titles; widened bangalore to Karnataka.",
    ]
    assert notes["replay_misses"] == []
    assert notes["postings_analysed"] == 3  # earlier rounds are kept
    assert notes["headline_count"] == 7  # still the first round's figure
    near = "within 30 km of bangalore"
    assert [p["search_area"] for p in result["postings"]] == [near, near, "Karnataka"]
    # Adding days keeps the search on the place asked for; moving to the state does not.
    assert [p["original_area"] for p in result["postings"]] == [True, True, False]


@pytest.mark.parametrize(
    ("where", "state", "new_where", "new_state"),
    [
        ("bangalore", "Karnataka", "", "Karnataka"),  # city to state
        ("Kerala", "", "", ""),  # state to country
        ("", "Karnataka", "", ""),  # already country-wide
    ],
)
def test_second_retry_widens_one_step(where, state, new_where, new_state):
    plan = SearchPlan(title_variants=["data analyst"], where=where, country="in").model_dump()
    wider, _ = widen(plan, 2, Broadening(extra_titles=[], containing_state=state))
    assert (wider["where"], wider["state"]) == (new_where, new_state)


def test_more_than_200_postings_are_analysed_in_parallel_batches(monkeypatch):
    for page in range(1, 6):
        adverts = [
            {
                "id": f"{page}-{n}",
                "title": "Data Analyst",
                "description": "SQL",
                "company": {"display_name": f"Company {page}-{n}"},
            }
            for n in range(50)
        ]
        recorder.save("adzuna", SEARCH | {"page": page}, {"count": 900, "results": adverts}, [])
    calls = []
    for page in range(1, 6):
        call = search_call(page)
        call["args"]["page"] = page
        calls.append(call)
    turns = [AIMessage(content="", tool_calls=calls)]
    extractor = use_script(monkeypatch, [assessment(clear=True)], turns)

    state = {"request": "Data Analyst, Bangalore", "target_n": 250}
    result = build_graph().invoke(state, CONFIG)

    assert sorted(extractor.sizes) == [25, 75, 75, 75]
    assert len(result["batch_results"]) == 250
    assert len(result["brief"]["run_notes"]["total_counts"]) == 1  # five pages, one total
    assert result["batch_results"][0]["skills"] == ["SQL"]
    used = result["brief"]["run_notes"]["model_used"]
    nodes = [call["node"] for call in used]
    assert nodes.count("analyse_batch") == 4  # parallel calls are all recorded
    assert {"assess_clarity", "plan_search", "fetch_agent", "write_brief"} <= set(nodes)
    assert {call["model"] for call in used} == {"scripted"}


def advert(number: int, text: str) -> dict:
    return {"id": str(number), "title": "Data Analyst", "description": text}


def test_batch_drops_unknown_ids_counts_missing_and_checks_skills(monkeypatch):
    answer = BatchResult(
        postings=[
            PostingExtraction(id="1", skills=["SQL", "Excel"], seniority="senior"),
            PostingExtraction(id="99", skills=["SQL"]),
        ]
    )
    monkeypatch.setattr(llm, "structured", lambda schema: Script(answer))
    update = analyse_batch({"batch": [advert(1, "Strong SQL"), advert(2, "Python")]})
    first, second = update["batch_results"]
    assert (first["skills"], first["rejected"], first["seniority"]) == (
        ["SQL"],
        ["Excel"],
        "senior",
    )
    assert (second["id"], second["method"]) == ("2", "missing")


def test_batch_falls_back_to_keywords_when_every_model_fails(monkeypatch):
    class Broken:
        def invoke(self, _messages, config=None):
            raise TimeoutError("secret detail")

    monkeypatch.setattr(llm, "structured", lambda schema: Broken())
    update = analyse_batch({"batch": [advert(1, "Python and SQL")]})
    assert update["batch_results"][0]["skills"] == ["SQL", "Python"]
    assert update["batch_results"][0]["method"] == "keywords"
    note = update["fallbacks"][0]
    assert "TimeoutError" in note and "secret detail" not in note


@pytest.mark.parametrize(
    ("planned", "saved"),
    [
        ("Bengaluru", "bangalore"),  # another spelling of the same city
        ("Bangalore, Karnataka", "bangalore"),
        ("India", ""),  # a country name means the whole country
    ],
)
def test_replay_does_not_depend_on_how_the_planner_spells_the_place(monkeypatch, planned, saved):
    search = SEARCH if saved else NO_RADIUS
    recorder.save("adzuna", search | {"where": saved}, {"count": 7, "results": [ITEM]}, [])
    use_script(monkeypatch, [assessment(clear=True)], [turn(1, "data analyst")], where=planned)
    notes = build_graph().invoke({"request": "Data Analyst"}, CONFIG)["brief"]["run_notes"]
    assert notes["replay_misses"] == []
    assert notes["headline_count"] == 7


def test_the_program_sets_the_radius_whatever_the_model_asks(monkeypatch):
    call = search_call(1)
    call["args"]["distance"] = 500
    turns = [AIMessage(content="", tool_calls=[call])]
    use_script(monkeypatch, [assessment(clear=True)], turns)
    result = build_graph().invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    notes = result["brief"]["run_notes"]
    assert "distance=30" in notes["searches"][0]  # so the saved search matched
    assert notes["total_counts"][0]["area"] == "within 30 km of bangalore"


def test_a_reply_says_when_the_title_has_another_page(monkeypatch):
    save_thirty_adverts()  # 900 matches
    use_script(monkeypatch, [assessment(clear=True)], [turn(1, "data analyst")])
    result = build_graph().invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    first_reply = next(m.content for m in result["messages"] if m.type == "tool")
    assert first_reply.endswith("Page 2 of this title has more results.")


def test_live_mode_keeps_the_planners_spelling(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE", "1")
    assert settle_place("Bengaluru", "in") == "Bengaluru"  # that is what will be recorded
    assert settle_place("India", "in") == ""


def save_thirty_adverts() -> None:
    """Enough relevant postings that there is no retry, so one round's messages can be checked."""
    adverts = [
        {"id": str(n), "title": "Data Analyst", "company": {"display_name": f"Company {n}"}}
        for n in range(30)
    ]
    recorder.save("adzuna", SEARCH, {"count": 900, "results": adverts}, [])


def test_an_identical_search_runs_only_once_and_is_not_counted(monkeypatch):
    save_thirty_adverts()
    spelled_differently = search_call(2, what="Data  Analyst")
    spelled_differently["args"]["page"] = 1  # the default, written out
    turns = [
        AIMessage(content="", tool_calls=[search_call(1), spelled_differently]),
        turn(3, "data analyst"),  # the same again, in a later turn
        turn(4, "mis executive"),  # a new search: still allowed with a cap of two
    ]
    use_script(monkeypatch, [assessment(clear=True)], turns)

    state = {"request": "Data Analyst, Bangalore", "max_searches": 2}
    result = build_graph().invoke(state, CONFIG)

    replies = [m.content for m in result["messages"] if m.type == "tool"]
    assert [r == "Already searched: see earlier result." for r in replies] == [
        False,
        True,
        True,
        False,
    ]
    notes = result["brief"]["run_notes"]
    assert len(notes["searches"]) == 1 and len(notes["replay_misses"]) == 1
    assert len(result["searched"]) == 2


def test_a_model_that_only_repeats_itself_ends_the_round(monkeypatch):
    save_thirty_adverts()
    turns = [turn(n, "data analyst") for n in range(20)]
    use_script(monkeypatch, [assessment(clear=True)], turns)
    result = build_graph().invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    assert sum(m.type == "ai" for m in result["messages"]) == 3  # one search, two repeats
    assert result["brief"]["run_notes"]["postings_analysed"] == 30
