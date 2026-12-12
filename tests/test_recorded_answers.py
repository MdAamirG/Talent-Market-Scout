"""A replay reuses what the live run asked, so questions.md shows what the recruiter saw."""

import json

import pytest
from langchain_core.messages import AIMessage

import cli
from scout.graph import build_graph
from tests.test_graph import CONFIG, done, saved_search, search_call, use_script  # noqa: F401

ASKED = "What kind of analyst are you looking for (e.g., Data, Business)?"


def earlier_brief(tmp_path) -> dict:
    """The parts of a live run's brief.json that a replay reads."""
    notes = {
        "hiring_request": {"role": "Data Analyst", "location": "Bangalore", "country_code": "in"},
        "assumptions": ["Assumed India."],
        "questions_asked": [ASKED],
        "answers_given": ["Data"],
    }
    path = tmp_path / "earlier.json"
    path.write_text(json.dumps({"run_notes": notes}))
    return cli.recorded_clarification(path)


def test_a_replay_reuses_the_questions_without_asking_the_model(monkeypatch, tmp_path):
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, [], turns)  # no assessment is scripted: calling for one would fail
    start = {"request": "Analyst, Bangalore", "recorded_clarification": earlier_brief(tmp_path)}
    result = build_graph().invoke(start, CONFIG)

    notes = result["brief"]["run_notes"]
    assert "__interrupt__" not in result
    assert (notes["questions_asked"], notes["answers_given"]) == ([ASKED], ["Data"])
    assert notes["assumptions"] == ["Assumed India."]
    assert "assess_clarity" not in {call["node"] for call in notes["model_used"]}

    folder = cli.save_outputs(result, tmp_path, "python cli.py 'Analyst, Bangalore'")
    text = (folder / "questions.md").read_text()
    assert f"**Q:** {ASKED}" in text and "those of the live run" in text


@pytest.mark.parametrize(
    "argv",
    [["A, B", "--answers-from", "x/brief.json", "--out", "s"], ["A, B", "--out", "s"]],
)
def test_the_recorded_command_is_the_one_first_run(argv):
    assert cli.typed_command(argv) == "python cli.py 'A, B' --out s"
