"""The web interface with a scripted model: the pause is a form, and the same run finishes."""

from pathlib import Path

import dotenv
import pytest
import streamlit
from langchain_core.messages import AIMessage
from streamlit.testing.v1 import AppTest

from scout import llm, recorder
from tests.test_graph import assessment, done, saved_search, search_call, use_script  # noqa: F401

APP = str(Path(__file__).parents[1] / "app.py")


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """Replay, without reading the developer's .env, and a graph and call cap of its own."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(recorder, "_run_ceiling", recorder.CALL_BUDGET)  # restored afterwards
    for name, value in (("SCOUT_LIVE", "0"), ("SCOUT_CACHE", "0"), ("GOOGLE_API_KEY", "test")):
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SCOUT_DB", str(tmp_path / "checkpoints.db"))  # not the project's
    streamlit.cache_resource.clear()


def submit(app: AppTest, label: str) -> AppTest:
    return next(button for button in app.button if button.label == label).click().run()


def ask(request: str) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.text_input(key="request").input(request)
    return submit(app, "Run agent")


def test_an_unclear_request_pauses_and_the_answer_resumes_the_same_run(monkeypatch):
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, [assessment(clear=False), assessment(clear=True)], turns)
    app = ask("Manager, India")

    question = next(box for box in app.text_input if box.label == "What kind of manager?")
    assert not app.get("download_button")  # nothing is searched or shown while it waits
    question.input("Data Analyst")
    submit(app, "Continue")

    assert [b.label for b in app.get("download_button")] == ["Download JSON", "Download Markdown"]
    text = "\n".join(block.value for block in app.markdown)
    assert "Asked: What kind of manager? Answered: Data Analyst" in text
    assert not app.error and not app.warning  # the search was saved, so nothing is missing

    assert [e.label for e in app.expander].count("Recorded examples") == 1
    assert app.expander[-1].label == "Recorded examples"

    # A later rerun only redraws: it must not call the graph, and so a model, again.
    monkeypatch.setattr(llm, "structured", lambda schema: pytest.fail("the graph ran again"))
    app.run()
    assert app.get("download_button") and not app.error


def test_a_second_question_starts_with_an_empty_box(monkeypatch):
    """Two rounds is the most the graph asks. An answer must not carry into the next form."""
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    unclear = assessment(clear=False)
    use_script(monkeypatch, [unclear, unclear, assessment(clear=True)], turns)
    app = ask("Manager, India")

    for answer in ("Not sure", "Data Analyst"):
        question = next(box for box in app.text_input if box.label == "What kind of manager?")
        assert question.value == ""
        question.input(answer)
        submit(app, "Continue")

    text = "\n".join(block.value for block in app.markdown)
    assert "Answered: Not sure" in text and "Answered: Data Analyst" in text
    assert app.get("download_button") and not app.error


def test_a_request_with_no_job_role_is_an_error_message(monkeypatch):
    use_script(monkeypatch, [assessment(clear=True, role="")], [])
    app = ask("123, Pune")
    assert [e.value for e in app.error] == [
        "I could not find a job role in this request. Try, for example, 'Data Analyst, Bangalore'."
    ]
    assert not app.get("download_button")


def test_a_search_with_no_saved_response_is_explained(monkeypatch):
    turns = [AIMessage(content="", tool_calls=[search_call(1, what="business analyst")]), done()]
    use_script(monkeypatch, [assessment(clear=True)], turns)
    app = ask("Data Analyst, Bangalore")
    assert any("no saved response" in warning.value for warning in app.warning)


def test_approving_the_plan_is_a_second_pause_with_editable_titles(monkeypatch):
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, [assessment(clear=False), assessment(clear=True)], turns)
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert app.checkbox(key="approve").value is False  # off unless asked for
    app.text_input(key="request").input("Manager, India")
    app.checkbox(key="approve").check()
    submit(app, "Run agent")

    next(box for box in app.text_input if box.label == "What kind of manager?").input("Data")
    submit(app, "Continue")
    assert [box.label for box in app.checkbox] == ["data analyst"]
    assert not app.get("download_button")  # still nothing searched

    app.checkbox[0].uncheck()  # no title left: asked once more
    submit(app, "Approve and search")
    assert any("at least one job title" in error.value for error in app.error)

    app.checkbox[0].check()  # a new form, so the box starts ticked again
    app.text_area[0].input("Senior Reporting Analyst")
    submit(app, "Approve and search")
    assert app.get("download_button") and not app.error
    text = "\n".join(block.value for block in app.markdown)
    assert "Plan edits: added Reporting Analyst" in text
    assert app.checkbox(key="approve").value is True  # the choice survives the pauses


def test_a_chosen_currency_is_remembered_within_the_session(monkeypatch):
    def scripted():
        turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
        use_script(monkeypatch, [assessment(clear=True)], turns)

    scripted()
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert app.selectbox(key="currency").value == "Saved preference"
    app.selectbox(key="currency").select("USD")
    submit(app, "Run agent")
    text = "\n".join(block.value for block in app.markdown)
    assert "Currency: USD (from the request)" in text

    scripted()
    app.selectbox(key="currency").select("Saved preference")
    submit(app, "Run agent")
    text = "\n".join(block.value for block in app.markdown)
    assert "Currency: USD (from memory)" in text and not app.error
