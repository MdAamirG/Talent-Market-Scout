"""The optional plan pause: approve, edit, re-ask once, and leave a normal run untouched."""

import pytest
from langchain_core.messages import AIMessage
from langgraph.types import Command

import cli
from scout.graph import build_graph, limit_for_reply, recursion_limit
from scout.nodes.approval import check_edits
from scout.nodes.fetch import widen
from scout.schemas import Broadening, SearchPlan
from tests.test_graph import (  # noqa: F401
    CONFIG,
    assessment,
    done,
    saved_search,
    search_call,
    use_script,
)

PLAN = SearchPlan(title_variants=["data analyst", "bi analyst"], where="bangalore", country="in")
AS_IS = {"titles": ["data analyst", "bi analyst"], "target_n": 100}


def searching(monkeypatch, assessments=None, titles=("data analyst",), broadenings=()):
    """A graph whose model searches the given titles and is then done."""
    calls = [search_call(n, title) for n, title in enumerate(titles, 1)]
    turns = [AIMessage(content="", tool_calls=calls), done()]
    assessments = assessments or [assessment(clear=True)]
    use_script(monkeypatch, assessments, turns, broadenings, plan=PLAN.model_copy(deep=True))
    return build_graph()


def pause(graph, **extra) -> dict:
    return graph.invoke(
        {"request": "Data Analyst, Bangalore", "approve_plan": True} | extra, CONFIG
    )


def resume(graph, reply, config=CONFIG) -> dict:
    return graph.invoke(Command(resume=reply), config)


def shown(result: dict) -> dict:
    return result["__interrupt__"][0].value["plan"]


def nodes_called(result: dict) -> list[str]:
    return [call["node"] for call in result["brief"]["run_notes"]["model_used"]]


def test_without_the_flag_there_is_no_pause_and_no_plan_in_the_notes(monkeypatch):
    result = searching(monkeypatch).invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    assert "__interrupt__" not in result
    assert "plan_review" not in result["brief"]["run_notes"]


def test_the_pause_shows_the_plan_before_anything_is_searched(monkeypatch):
    paused = pause(searching(monkeypatch))
    assert shown(paused) == {
        "role": "Data Analyst",
        "titles": ["data analyst", "bi analyst"],
        "area": "within 30 km of bangalore",
        "radius_km": 30,
        "max_days_old": 30,
        "target_n": 100,
        "problem": "",
    }
    assert not paused.get("searches") and not paused.get("raw_postings")


def test_approving_unchanged_runs_the_plan_without_planning_again(monkeypatch):
    graph = searching(monkeypatch)
    pause(graph)
    result = resume(graph, AS_IS)
    review = result["brief"]["run_notes"]["plan_review"]
    assert review["titles"] == ["data analyst", "bi analyst"]
    assert review["titles_added"] == review["titles_removed"] == []
    assert not review["edits_rejected"]
    assert nodes_called(result).count("plan_search") == 1  # the resume did not plan again


def test_edits_change_the_search_and_are_recorded(monkeypatch):
    graph = searching(monkeypatch, titles=("bi analyst", "data analyst"))
    pause(graph)
    edited = ["data analyst", "Senior Reporting Analyst", "Analyst, Data Science"]
    result = resume(graph, {"titles": edited, "target_n": "50"})

    assert result["search_plan"]["title_variants"] == [
        "data analyst",
        "Reporting Analyst",  # the level word is stripped
        "Analyst, Data Science",  # a comma is part of the title
    ]
    assert result["target_n"] == result["brief"]["run_notes"]["target_n"] == 50
    review = result["brief"]["run_notes"]["plan_review"]
    assert review["titles_removed"] == ["bi analyst"]
    assert review["titles_added"] == ["Reporting Analyst", "Analyst, Data Science"]
    assert (review["target_planned"], review["target_n"]) == (100, 50)
    # The model still asked for the removed title; Python never sent that request.
    assert result["searched"] and not [key for key in result["searched"] if "bi analyst" in key]


def test_bad_edits_are_asked_about_once_more_and_then_fixed(monkeypatch):
    graph = searching(monkeypatch)
    pause(graph)
    again = resume(graph, {"titles": ["Senior"], "target_n": 10})
    assert "at least one job title" in shown(again)["problem"]
    assert "at least 30" in shown(again)["problem"]
    assert shown(again)["titles"] == ["data analyst", "bi analyst"]

    result = resume(graph, {"titles": ["data analyst"], "target_n": 40})
    assert result["search_plan"]["title_variants"] == ["data analyst"]
    assert result["target_n"] == 40
    assert result["assumptions"] == []


def test_bad_edits_twice_keep_the_original_plan_and_say_so(monkeypatch):
    graph = searching(monkeypatch)
    pause(graph)
    resume(graph, {"titles": [], "target_n": 100})
    result = resume(graph, {"titles": ["data analyst"], "target_n": "many"})

    assert "__interrupt__" not in result  # only one more try
    assert result["search_plan"]["title_variants"] == ["data analyst", "bi analyst"]
    assert result["target_n"] == 100
    assert any("original plan was searched" in line for line in result["assumptions"])
    assert result["brief"]["run_notes"]["plan_review"]["edits_rejected"]


@pytest.mark.parametrize("title", ["Senior", "jr.", "Lead", "Entry level", "  ", "--"])
def test_a_level_or_a_blank_is_not_a_title(title):
    plan = {"title_variants": ["data analyst"], "target_n": 100}
    titles, _, problem = check_edits({"titles": [title]}, plan)
    assert titles == [] and "job title" in problem


def test_both_pauses_in_one_run(monkeypatch):
    assessments = [assessment(clear=False), assessment(clear=True)]
    graph = searching(monkeypatch, assessments=assessments)
    first = pause(graph)
    assert first["__interrupt__"][0].value == {"questions": ["What kind of manager?"]}
    second = resume(graph, ["Data Analyst"])
    assert shown(second)["titles"] == ["data analyst", "bi analyst"]
    notes = resume(graph, AS_IS)["brief"]["run_notes"]
    assert notes["answers_given"] == ["Data Analyst"] and notes["plan_review"]


def test_a_raised_target_gets_a_higher_step_limit(monkeypatch):
    reply = {"titles": ["data analyst"], "target_n": 300}
    assert limit_for_reply(reply, 100) == recursion_limit(300) > recursion_limit(100)
    assert limit_for_reply({"target_n": None}, 100) == recursion_limit(100)

    graph = searching(monkeypatch)
    pause(graph)
    config = CONFIG | {"recursion_limit": limit_for_reply(reply, 100)}
    assert resume(graph, reply, config)["target_n"] == 300


def test_broadening_cannot_bring_back_a_removed_title():
    plan = {"title_variants": ["data analyst"], "max_days_old": 30}
    suggestion = Broadening(extra_titles=["BI Analyst", "Reporting Analyst"])
    widened, _ = widen(plan, 1, suggestion, {"bi analyst"})
    assert widened["title_variants"] == ["data analyst", "Reporting Analyst"]


def test_the_terminal_removes_by_number_and_adds_one_per_line(monkeypatch):
    plan = {
        "role": "Data Analyst",
        "titles": ["data analyst", "bi analyst"],
        "area": "within 30 km of Bangalore",
        "radius_km": 30,
        "max_days_old": 30,
        "target_n": 100,
        "problem": "",
    }
    typed = iter(["2", "Analyst, Data Science", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(typed))
    assert cli.ask_about_plan(plan) == {
        "titles": ["data analyst", "Analyst, Data Science"],
        "target_n": 100,
    }
    monkeypatch.setattr("builtins.input", lambda prompt: "")  # Enter at every prompt
    assert cli.ask_about_plan(plan) == {"titles": plan["titles"], "target_n": 100}
