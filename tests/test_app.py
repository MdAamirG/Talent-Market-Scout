"""The web interface with a scripted model: the pause is a form, and the same run finishes."""

from pathlib import Path

import pytest
import streamlit
from langchain_core.messages import AIMessage
from streamlit.testing.v1 import AppTest

from scout import llm
from tests.test_graph import assessment, done, saved_search, search_call, use_script  # noqa: F401

APP = str(Path(__file__).parents[1] / "app.py")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Replay, whatever .env says (it never overrides what is set), and a graph of its own."""
    for name, value in (("SCOUT_LIVE", "0"), ("SCOUT_CACHE", "0"), ("GOOGLE_API_KEY", "test")):
        monkeypatch.setenv(name, value)
    streamlit.cache_resource.clear()


def submit(app: AppTest, label: str) -> AppTest:
    return next(button for button in app.button if button.label == label).click().run()


def ask(request: str) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.text_input(key="request").input(request)
    return submit(app, "Run")


def test_an_unclear_request_pauses_and_the_answer_resumes_the_same_run(monkeypatch):
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, [assessment(clear=False), assessment(clear=True)], turns)
    app = ask("Manager, India")

    question = next(box for box in app.text_input if box.label == "What kind of manager?")
    assert not app.get("download_button")  # nothing is searched or shown while it waits
    question.input("Data Analyst")
    submit(app, "Answer and continue")

    assert [b.label for b in app.get("download_button")] == ["Download JSON", "Download Markdown"]
    text = "\n".join(block.value for block in app.markdown)
    assert "Asked: What kind of manager? Answered: Data Analyst" in text
    assert not app.error and not app.warning  # the search was saved, so nothing is missing

    # A later rerun only redraws: it must not call the graph, and so a model, again.
    monkeypatch.setattr(llm, "structured", lambda schema: pytest.fail("the graph ran again"))
    app.run()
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
