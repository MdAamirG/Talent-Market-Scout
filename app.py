"""The web interface: streamlit run app.py.

Streamlit runs this whole file again after every click, so nothing here keeps a run in a local
variable. The graph waits in its checkpointer, and the session remembers only which run it is on
(`thread_id`) and what it is waiting for.
"""

import os
import uuid
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from langgraph.types import Command

from cli import setup_logging
from scout import llm, recorder, render
from scout.graph import build_graph, recursion_limit

ROOT = Path(__file__).parent
# With SCOUT_LIVE=1 one run may send this many requests, so a click cannot use up the budget.
LIVE_CALLS_PER_RUN = 4
# Requests whose searches are saved, with the settings they were recorded with. A replay only
# answers exactly the searches that were saved.
EXAMPLES = {
    "Data Analyst, Bangalore": {"target": 100, "max_searches": 2, "hint": "No questions expected."},
    "Engineer, Texas": {
        "target": 100,
        "max_searches": 2,
        "hint": "It asks what you mean. Answer 'Software engineer in Austin' to use saved results.",
    },
    "Software Engineer, Austin": {
        "target": 250,
        "max_searches": 6,
        "hint": "Over 200 postings, so they are analysed in parallel batches.",
    },
}
STEPS = {
    "intake": "Read the request",
    "assess_clarity": "Checked whether the request is clear",
    "ask_user": "Recorded your answers",
    "plan_search": "Planned the search",
    "fetch_agent": "The model decided the next search",
    "tools": "Searched for postings",
    "dedupe_filter": "Removed duplicates and other job titles",
    "broaden_plan": "Too few postings, so the search was broadened",
    "analyse_batch": "Read a batch of adverts",
    "compute_metrics": "Computed the figures",
    "write_brief": "Wrote the brief",
}


@st.cache_resource
def graph():
    """One compiled graph and checkpointer for the server, so a paused run survives reruns."""
    return build_graph()


def shown(markdown: str) -> str:
    """Streamlit reads text between dollar signs as maths, which would garble US salaries."""
    return markdown.replace("$", "\\$")


def advance(step: dict | Command) -> None:
    """Run the graph until it pauses or ends, showing each node, and note which happened."""
    config = st.session_state.config
    st.session_state.phase = "idle"  # a click during a run stops it: leave no stale question behind
    try:
        with st.status("Working...", expanded=True) as status:
            for update in graph().stream(step, config, stream_mode="updates"):
                for node in update:
                    if node in STEPS:
                        st.session_state.steps.append(STEPS[node])
                        st.write(STEPS[node])
            status.update(label="Done", state="complete")
        snapshot = graph().get_state(config)
    except Exception as error:  # only the type: a message could carry a URL with a key in it
        st.error(f"The run failed ({type(error).__name__}). Please try again.")
        return
    if snapshot.interrupts:  # ask_user called interrupt(): show its questions
        st.session_state.questions = snapshot.interrupts[0].value["questions"]
        st.session_state.pause += 1
        st.session_state.phase = "paused"
    else:
        st.session_state.result = snapshot.values
        st.session_state.phase = "done"
    st.rerun()  # draw the page for the new phase


def start(request: str, target: int) -> None:
    """A new thread_id for each request, so one run never sees another's state."""
    max_searches = EXAMPLES.get(request, {}).get("max_searches")
    recorder.cap_this_run(LIVE_CALLS_PER_RUN)
    st.session_state.config = {
        "configurable": {"thread_id": str(uuid.uuid4())},
        "recursion_limit": recursion_limit(target, max_searches),
    }
    st.session_state.pause = 0
    st.session_state.steps = []
    advance({"request": request, "target_n": target, "max_searches": max_searches})


def use_example() -> None:
    """Fill the form with a recorded request and its settings."""
    if name := st.session_state.example:
        st.session_state.request = name
        st.session_state.target = EXAMPLES[name]["target"]


def show_brief(result: dict) -> None:
    if result.get("stop_reason"):
        st.error(result["stop_reason"])
        return
    if result["brief"]["run_notes"]["replay_misses"]:
        st.warning(
            "Some searches have no saved response, so this brief is incomplete. "
            "Try a recorded request."
        )
    brief_json, brief_md = render.files(result)
    left, right = st.columns(2)
    left.download_button("Download JSON", brief_json, "brief.json", "application/json")
    right.download_button("Download Markdown", brief_md, "brief.md", "text/markdown")
    st.markdown(shown(brief_md))


def show_samples() -> None:
    """The runs recorded in the repository, readable without running anything."""
    with st.expander("Recorded examples"):
        folders = sorted(p.name for p in (ROOT / "samples").iterdir() if p.is_dir())
        name = st.selectbox("Sample", folders, index=None)
        if name:
            st.markdown(shown((ROOT / "samples" / name / "questions.md").read_text()))
            st.markdown(shown((ROOT / "samples" / name / "brief.md").read_text()))


def main() -> None:
    load_dotenv(ROOT / ".env")
    setup_logging()  # also stops httpx logging Adzuna URLs, which contain the keys
    llm.enable_dev_cache()
    st.set_page_config(page_title="Talent Market Scout")
    st.title("Talent Market Scout")
    st.markdown("Turn a hiring request into a talent market brief built from real job postings.")
    if not os.getenv("GOOGLE_API_KEY"):
        st.error("Gemini key required: set GOOGLE_API_KEY in .env or in the app's secrets.")
        st.stop()
    if recorder.live_mode():
        st.warning(
            f"Live mode: searches with no saved response call Adzuna. "
            f"{recorder.calls_used()} of {recorder.CALL_BUDGET} calls used."
        )
    else:
        st.caption("Replay mode: job searches are answered from saved responses, with no calls.")

    state = st.session_state
    state.setdefault("phase", "idle")
    state.setdefault("target", 100)
    st.selectbox(
        "Try a recorded request", list(EXAMPLES), index=None, key="example", on_change=use_example
    )
    if state.example:
        st.caption(EXAMPLES[state.example]["hint"])
    with st.form("request_form"):
        request = st.text_input(
            "Hiring request", key="request", placeholder="e.g. Data Analyst, Bangalore"
        )
        target = st.number_input("Relevant postings to aim for", min_value=30, key="target")
        submitted = st.form_submit_button("Run", type="primary")
    if submitted:
        if request.strip():
            start(request.strip(), int(target))
        else:
            st.error("Type a job role and a place first.")

    if state.phase != "idle":
        with st.expander("Steps so far"):
            st.markdown("\n".join(f"{n}. {step}" for n, step in enumerate(state.steps, 1)))
    if state.phase == "paused":
        st.subheader("A question before searching")
        run = state.config["configurable"]["thread_id"]
        # Keys name the run and the pause, so a later question never shows an earlier answer.
        with st.form(f"answers-{run}-{state.pause}"):
            answers = [
                st.text_input(question, key=f"answer-{run}-{state.pause}-{number}")
                for number, question in enumerate(state.questions)
            ]
            if st.form_submit_button("Answer and continue"):
                advance(Command(resume=answers))
    elif state.phase == "done":
        show_brief(state.result)
    show_samples()


main()
