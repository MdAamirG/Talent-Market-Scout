"""The web interface: streamlit run app.py.

Streamlit runs this whole file again after every click, so nothing here keeps a run in a local
variable. The graph waits in its checkpointer, and the session remembers only which run it is on
(`thread_id`) and what it is waiting for.
"""

import json
import os
import uuid
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from langgraph.types import Command
from streamlit.delta_generator import DeltaGenerator

from cli import setup_logging
from scout import checkpoints, currency, llm, recorder, render, web_view
from scout.graph import build_graph, limit_for_reply, recursion_limit

ROOT = Path(__file__).parent
# With SCOUT_LIVE=1 one run may send this many requests, so a click cannot use up the budget.
LIVE_CALLS_PER_RUN = 4
# The select's first choice: pass no currency, so the saved one (if any) is used.
SAVED = "Saved preference"
# The sample run behind the Austin chip, so the count on the chip is read, not typed.
AUSTIN_SAMPLE = ROOT / "samples" / "send_demo_software-engineer_austin" / "brief.json"
# Requests whose searches are saved, with the settings they were recorded with. A replay only
# answers exactly the searches that were saved.
EXAMPLES = {
    "Engineer, Texas": {"target": 100, "max_searches": 2, "note": "asks a question"},
    "Data Analyst, Bangalore": {"target": 100, "max_searches": 2, "note": "clear"},
    "Software Engineer, Austin": {"target": 250, "max_searches": 6, "note": ""},
}
# The saved searches only match these answers, and the questions do not say so.
TEXAS_HINT = "For the recorded results, answer 'Software engineer' and 'Austin'."
STEPS = {
    "intake": "Read the request",
    "assess_clarity": "Checked whether the request is clear",
    "ask_user": "Recorded your answers",
    "plan_search": "Planned the search",
    "review_plan": "Received your answer on the plan",
    "apply_plan": "Checked your plan",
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
    """One compiled graph for the server. Its checkpoints are on disk, but the thread_id lives
    in the browser session, so after a server restart a paused run is resumed with the CLI."""
    saver = checkpoints.sqlite_checkpointer()
    return build_graph(saver, checkpoints.sqlite_store(saver))


def shown(markdown: str) -> str:
    """Streamlit reads text between dollar signs as maths, which would garble US salaries."""
    return markdown.replace("$", "\\$")


def advance(step: dict | Command, progress: DeltaGenerator) -> None:
    """Run the graph until it pauses or ends, showing each node, and note which happened."""
    config = st.session_state.config
    st.session_state.phase = "idle"  # a click during a run stops it: leave no stale question behind
    try:
        with progress, st.status("Working...", expanded=True) as status:
            for update in graph().stream(step, config, stream_mode="updates"):
                for node in update:
                    if node in STEPS:
                        st.session_state.steps.append(node)
                        st.write(STEPS[node])
            status.update(label="Done", state="complete")
        snapshot = graph().get_state(config)
    except Exception as error:  # only the type: a message could carry a URL with a key in it
        progress.error(f"The run failed ({type(error).__name__}). Please try again.")
        return
    if snapshot.interrupts:  # a node called interrupt(): show its questions or its plan
        paused = snapshot.interrupts[0].value
        st.session_state.questions = paused.get("questions", [])
        st.session_state.plan = paused.get("plan")
        st.session_state.pause += 1
        st.session_state.phase = "paused"
    else:
        st.session_state.result = snapshot.values
        st.session_state.phase = "done"
    st.rerun()  # draw the page for the new phase


def start(request: str, target: int, approve: bool, chosen: str, progress: DeltaGenerator) -> None:
    """A new thread_id for each request, so one run never sees another's state."""
    max_searches = EXAMPLES.get(request, {}).get("max_searches")
    recorder.cap_this_run(LIVE_CALLS_PER_RUN)
    st.session_state.config = {
        "configurable": {"thread_id": str(uuid.uuid4())},
        "recursion_limit": recursion_limit(target, max_searches),
    }
    st.session_state.pause = 0
    st.session_state.steps = []
    # The form is not drawn during a pause, so Streamlit forgets its values: keep them here.
    st.session_state.asked, st.session_state.asked_target = request, target
    st.session_state.asked_approve, st.session_state.asked_currency = approve, chosen
    step = {"request": request, "target_n": target, "max_searches": max_searches}
    memory = {"user_id": st.session_state.user_id, "currency": None if chosen == SAVED else chosen}
    advance(step | {"approve_plan": approve} | memory, progress)


def use_example(name: str) -> None:
    """Fill the form with a recorded request and its settings."""
    st.session_state.request = name
    st.session_state.target = EXAMPLES[name]["target"]


@st.cache_data
def chip_note(name: str) -> str:
    if note := EXAMPLES[name]["note"]:
        return note
    notes = json.loads(AUSTIN_SAMPLE.read_text())["run_notes"]
    return f"{notes['postings_analysed']} postings"


def request_card(progress: DeltaGenerator) -> None:
    """The request form and the recorded requests. A run reports in `progress`."""
    with st.container(key="request-card"):
        with st.form("request_form", border=False):
            wide, narrow, picker, button = st.columns(4)  # the stylesheet sets their widths
            request = wide.text_input(
                "Hiring request", key="request", placeholder="e.g. Data Analyst, Bangalore"
            )
            target = narrow.number_input("Postings to aim for", min_value=30, key="target")
            chosen = picker.selectbox("Currency", [SAVED, *currency.CURRENCIES], key="currency")
            submitted = button.form_submit_button("Run agent", type="primary", width="stretch")
            approve = st.checkbox("Approve the search plan first", key="approve")
        with st.container(key="chips", horizontal=True, vertical_alignment="center"):
            st.html(
                '<span class="tms tms-muted" style="font-size:13px">Recorded requests:</span>',
                width="content",
            )
            for number, name in enumerate(EXAMPLES):
                st.button(
                    f"{name} · {chip_note(name)}",
                    key=f"chip-{number}",
                    type="primary" if st.session_state.request == name else "secondary",
                    on_click=use_example,
                    args=(name,),
                )
    if submitted:
        if request.strip():
            start(request.strip(), int(target), approve, chosen, progress)
        else:
            st.error("Type a job role and a place first.")


def question_form(run: str) -> list[str] | None:
    """One box for each question ask_user paused on. None until the answers are sent."""
    state = st.session_state
    st.html(web_view.pause_heading(state.asked))
    # Keys name the run and the pause, so a later question never shows an earlier answer.
    with st.form(f"answers-{run}-{state.pause}", border=False):
        answers = [
            st.text_input(
                shown(question),
                key=f"answer-{run}-{state.pause}-{number}",
                placeholder="Type your answer",
            )
            for number, question in enumerate(state.questions)
        ]
        with st.container(key="pause-actions", horizontal=True, vertical_alignment="center"):
            submitted = st.form_submit_button("Continue", type="primary")
            st.html(web_view.pause_note(), width="content")
        if state.asked == "Engineer, Texas":
            st.html(web_view.small_print(TEXAS_HINT))
    return answers if submitted else None


def plan_form(run: str) -> dict | None:
    """The plan review_plan paused on, with its titles and target open to editing."""
    state = st.session_state
    plan, key = state.plan, f"{run}-{state.pause}"
    st.html(web_view.plan_heading())
    if plan["problem"]:
        st.error(f"Those edits could not be used: {shown(plan['problem'])}. One more try.")
    st.html(web_view.plan_facts(plan))
    with st.form(f"plan-{key}", border=False):
        with st.container(key="plan-titles"):
            st.markdown("**Job titles to search**")
            kept = [
                title
                for number, title in enumerate(plan["titles"])
                if st.checkbox(shown(title), value=True, key=f"title-{key}-{number}")
            ]
        added = st.text_area("Add titles, one per line", key=f"added-{key}")
        # No minimum on the box: the rule lives in apply_plan, which asks again.
        target = st.number_input(
            "Postings to aim for", value=plan["target_n"], step=1, key=f"target-{key}"
        )
        with st.container(key="pause-actions", horizontal=True, vertical_alignment="center"):
            submitted = st.form_submit_button("Approve and search", type="primary")
        note = f"'{plan['role']}' always counts, even if you untick it. Level words are removed."
        st.html(web_view.small_print(note))
    if not submitted:
        return None
    lines = [line.strip() for line in added.splitlines() if line.strip()]
    return {"titles": kept + lines, "target_n": target}


def show_pause(progress: DeltaGenerator) -> None:
    """The questions or the plan the graph paused on, and the nodes run so far."""
    state = st.session_state
    st.html(web_view.waiting_request(state.asked))
    run = state.config["configurable"]["thread_id"]
    with st.container(key="pause-row"):
        main_column, side_column = st.columns(2)  # the stylesheet sets their widths
    with main_column, st.container(key="pause-card"):
        reply = plan_form(run) if state.plan else question_form(run)
    side_column.html(web_view.steps_so_far(state.steps, len(state.questions)))
    if reply is None:
        return
    if state.plan:
        max_searches = EXAMPLES.get(state.asked, {}).get("max_searches")
        limit = limit_for_reply(reply, state.asked_target, max_searches)
        state.config = state.config | {"recursion_limit": limit}
    advance(Command(resume=reply), progress)


def show_brief(result: dict) -> None:
    if result.get("stop_reason"):
        st.error(result["stop_reason"])
        return
    brief = result["brief"]
    if brief["run_notes"]["replay_misses"]:
        st.warning(
            "Some searches have no saved response, so this brief is incomplete. "
            "Try a recorded request."
        )
    brief_json, brief_md = render.files(result)
    with st.container(key="brief-head"):
        st.html('<div class="tms"><p class="tms-lbl">Talent market brief</p></div>')
        with st.container(key="title-row", horizontal=True, horizontal_alignment="distribute"):
            st.html(web_view.title(brief), width="content")
            with st.container(key="downloads", horizontal=True, width="content"):
                st.download_button("Download JSON", brief_json, "brief.json", "application/json")
                st.download_button("Download Markdown", brief_md, "brief.md", "text/markdown")
        st.html(web_view.summary(result))
    st.html(web_view.dashboard(result))
    with st.expander("Run notes and evidence"):
        st.html(web_view.run_notes(brief["run_notes"]))
        # The cards shorten the findings; their sentences, evidence links and full notes are here.
        st.markdown(shown(brief_md[brief_md.index("## Insights") :]))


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
    st.set_page_config(page_title="Talent Market Scout", layout="wide")
    st.html(ROOT / "scout" / "web_style.css")
    state = st.session_state
    state.setdefault("phase", "idle")
    state.setdefault("request", state.get("asked", next(iter(EXAMPLES))))
    state.setdefault("target", state.get("asked_target", 100))
    state.setdefault("approve", state.get("asked_approve", False))
    state.setdefault("currency", state.get("asked_currency", SAVED))
    # One id per browser session: visitors of the public demo must not share a preference.
    state.setdefault("user_id", f"web-{uuid.uuid4().hex[:12]}")
    paused = state.phase == "paused"
    st.html(web_view.header(compact=paused))
    if not os.getenv("GOOGLE_API_KEY"):
        st.error("Gemini key required: set GOOGLE_API_KEY in .env or in the app's secrets.")
        st.stop()
    # Each part keeps its own place in every phase. Streamlit reuses whatever is at a position, so
    # a part that moved could leave a copy of itself on screen while the next run works.
    top, progress, brief_area, samples = (
        st.container(key=name) for name in ("top", "progress", "brief-area", "samples")
    )
    if paused:
        with top:
            show_pause(progress)
        return
    with top:
        st.html(web_view.banner(recorder.live_mode(), recorder.calls_used(), recorder.CALL_BUDGET))
        request_card(progress)
    if state.phase == "done":
        with brief_area:
            show_brief(state.result)
    with samples:
        show_samples()


main()
