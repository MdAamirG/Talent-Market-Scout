"""Runs are saved in a SQLite file, so a new process can finish a paused one."""

import sys

import pytest
from langchain_core.messages import AIMessage
from langgraph.types import Command

import cli
from scout import checkpoints, recorder
from scout.graph import build_graph
from tests.test_graph import (  # noqa: F401
    CONFIG,
    assessment,
    done,
    saved_search,
    search_call,
    use_script,
)

QUESTIONS = (
    [assessment(clear=False), assessment(clear=True)],
    {"request": "Manager, India"},
    ["Data Analyst"],
)
PLAN = (
    [assessment(clear=True)],
    {"request": "Data Analyst, Bangalore", "approve_plan": True},
    {"titles": ["data analyst"], "target_n": 100},
)


def a_new_process(path):
    """Everything a restart rebuilds: the connection, the checkpointer and the graph."""
    return build_graph(checkpoints.sqlite_checkpointer(path))


def searching(monkeypatch, assessments):
    turns = [AIMessage(content="", tool_calls=[search_call(1)]), done()]
    use_script(monkeypatch, assessments, turns)


@pytest.mark.parametrize(("assessments", "start", "reply"), [QUESTIONS, PLAN])
def test_a_paused_run_survives_a_restart(tmp_path, monkeypatch, assessments, start, reply):
    searching(monkeypatch, list(assessments))
    path = tmp_path / "db" / "checkpoints.db"  # the folder does not exist yet
    before = a_new_process(path)
    pause = before.invoke(start, CONFIG)["__interrupt__"][0].value
    before.checkpointer.conn.close()

    after = a_new_process(path)
    assert after.get_state(CONFIG).interrupts[0].value == pause
    result = after.invoke(Command(resume=reply), CONFIG)
    assert result["brief"]["run_notes"]["postings_analysed"] == 1
    after.checkpointer.conn.close()

    # Read the finished run back from disk: messages, search results and all.
    assert a_new_process(path).get_state(CONFIG).values["brief"] == result["brief"]


def test_scout_db_chooses_the_file(tmp_path, monkeypatch):
    monkeypatch.delenv("SCOUT_DB", raising=False)
    assert checkpoints.db_path() == checkpoints.DEFAULT_DB
    monkeypatch.setenv("SCOUT_DB", str(tmp_path / "mine.db"))
    checkpoints.sqlite_checkpointer()
    assert (tmp_path / "mine.db").exists()


def test_a_project_folder_that_cannot_be_written_uses_a_temporary_file(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")  # a file where the folder should be
    monkeypatch.setattr(checkpoints, "DEFAULT_DB", tmp_path / "file" / "checkpoints.db")
    monkeypatch.setattr(checkpoints.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.delenv("SCOUT_DB", raising=False)
    checkpoints.sqlite_checkpointer()
    assert (tmp_path / "tmp" / "scout" / "checkpoints.db").exists()

    monkeypatch.setenv("SCOUT_DB", str(tmp_path / "file" / "chosen.db"))
    with pytest.raises(OSError):  # a chosen path is never swapped
        checkpoints.sqlite_checkpointer()


def test_a_run_killed_after_any_checkpoint_can_be_finished(tmp_path, monkeypatch):
    """A killed process leaves checkpoints up to some point. Cut a finished run back to each one."""
    searching(monkeypatch, [assessment(clear=True)])
    graph = a_new_process(tmp_path / "checkpoints.db")
    finished = graph.invoke({"request": "Data Analyst, Bangalore"}, CONFIG)
    saved = [s.config["configurable"]["checkpoint_id"] for s in graph.get_state_history(CONFIG)]
    assert len(saved) > 8

    conn = graph.checkpointer.conn
    for checkpoint_id in saved[1:]:  # newest first; ids sort by time
        for table in ("checkpoints", "writes"):
            conn.execute(f"DELETE FROM {table} WHERE checkpoint_id > ?", (checkpoint_id,))
        conn.commit()
        searching(monkeypatch, [assessment(clear=True)])  # a new process has a model again
        result = cli.saved_run(graph, {**CONFIG})
        assert result["brief"]["insights"] == finished["brief"]["insights"]
        assert (
            result["brief"]["run_notes"]["searches"] == finished["brief"]["run_notes"]["searches"]
        )


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    """Run cli.py offline; `typed` is what input() gives back, and an exception is raised."""
    monkeypatch.setattr(cli, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(recorder, "_run_ceiling", recorder.CALL_BUDGET)  # restored afterwards
    for name, value in (("GOOGLE_API_KEY", "test"), ("SCOUT_CACHE", "0")):
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SCOUT_DB", str(tmp_path / "checkpoints.db"))

    def run(*argv, typed=""):
        def answer(prompt):
            if isinstance(typed, BaseException):
                raise typed
            return typed

        monkeypatch.setattr("builtins.input", answer)
        monkeypatch.setattr(sys, "argv", ["cli.py", *argv, "--out", str(tmp_path / "out")])
        cli.main()

    return run


def run_id(output: str) -> str:
    return output.split("Run ", 1)[1].split()[0]


def test_the_cli_resumes_a_run_stopped_at_a_question(tmp_path, monkeypatch, capsys, terminal):
    searching(monkeypatch, [assessment(clear=False), assessment(clear=True)])
    with pytest.raises(SystemExit) as stopped:
        terminal("Manager, India", typed=KeyboardInterrupt())
    thread_id = run_id(capsys.readouterr().out)
    assert f"python cli.py --resume {thread_id}" in str(stopped.value)

    terminal("--resume", thread_id, typed="Data Analyst")
    asked = (tmp_path / "out" / "manager-india" / "questions.md").read_text()
    assert "What kind of manager?" in asked and "Data Analyst" in asked


def test_the_cli_resumes_a_run_stopped_part_way(tmp_path, monkeypatch, capsys, terminal):
    class Stops:
        def invoke(self, messages, config=None):
            raise KeyboardInterrupt

    use_script(monkeypatch, [assessment(clear=True)], [])
    working = cli.llm.chat_with_tools
    monkeypatch.setattr(cli.llm, "chat_with_tools", lambda tools: Stops())
    with pytest.raises(SystemExit):
        terminal("Data Analyst, Bangalore")
    thread_id = run_id(capsys.readouterr().out)

    monkeypatch.setattr(cli.llm, "chat_with_tools", working)
    terminal("--resume", thread_id)
    assert (tmp_path / "out" / "data-analyst-bangalore" / "brief.md").exists()


def test_the_cli_says_when_there_is_no_such_run(terminal):
    with pytest.raises(SystemExit) as stopped:
        terminal("--resume", "nothing-here")
    assert "No saved run 'nothing-here'" in str(stopped.value)


def test_resume_takes_no_request():
    with pytest.raises(SystemExit):
        cli.parse_args(["--resume", "abc", "Data Analyst, Pune"])
