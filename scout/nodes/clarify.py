"""Understand the request, pausing to ask the recruiter only when we have to."""

import logging

from langgraph.types import interrupt

from scout import llm, metrics
from scout.nodes.trace import logged
from scout.schemas import ClarityAssessment
from scout.state import ScoutState

logger = logging.getLogger("scout.graph")
MAX_CLARIFY_ROUNDS = 2
DEFAULT_TARGET = 100
FALLBACK_QUESTION = "Which job role, and in which city or country, should I search?"

SYSTEM = """You check whether a hiring request is specific enough to search a job board.
We need a job role and a place (city, region or country).
- "Data Analyst, Bangalore" is clear.
- "Manager, India" is unclear: we cannot tell what kind of manager.
If it is unclear, ask at most 2 short questions, only about things that change the search.
Treat answers such as "anything" or "idk" as permission to choose, and record the choice
in assumptions."""

NO_MORE_QUESTIONS = """
You may not ask any more questions. Choose sensible values, set is_clear to true and record
every choice in assumptions."""


@logged
def intake(state: ScoutState) -> dict:
    """Start the counters, so later nodes never have to guess whether a field exists."""
    return {
        "clarify_rounds": 0,
        "clarification_qa": [],
        "assumptions": [],
        "target_n": max(state.get("target_n") or DEFAULT_TARGET, metrics.ENOUGH),
        "fetch_attempts": 0,
        "round_searches": 0,
        "relevant_count": 0,
        "headline_count": None,
    }


@logged
def assess_clarity(state: ScoutState) -> dict:
    """Parse the request with the model. Python, not the model, enforces the round limit."""
    last_round = state["clarify_rounds"] >= MAX_CLARIFY_ROUNDS
    history = "\n".join(
        f"Q: {qa['question']}\nA: {qa['answer']}" for qa in state["clarification_qa"]
    )
    calls: list[dict] = []
    messages = [
        ("system", SYSTEM + (NO_MORE_QUESTIONS if last_round else "")),
        ("human", f"Request: {state['request']}\n{history}"),
    ]
    result: ClarityAssessment = llm.ask(
        llm.structured(ClarityAssessment), messages, "assess_clarity", calls
    )
    request = result.request
    assumptions = list(result.assumptions)
    if last_round and not request.role.strip():
        request.role = state["request"]
        assumptions.append(f"No role was given, so the request text '{state['request']}' is used.")

    questions = [] if result.is_clear or last_round else result.questions[:2] or [FALLBACK_QUESTION]
    logger.info("   clear=%s questions=%s", not questions, questions)
    return {
        "hiring_request": request.model_dump(),
        "assumptions": assumptions,
        "pending_questions": questions,
        "models_used": calls,
    }


def route_after_assess(state: ScoutState) -> str:
    """The clarify-or-skip conditional edge."""
    return "ask_user" if state["pending_questions"] else "plan_search"


@logged
def ask_user(state: ScoutState) -> dict:
    """Pause for the recruiter. This node re-runs on resume, so it does no other work."""
    questions = state["pending_questions"]
    reply = interrupt({"questions": questions})
    answers = [str(a) for a in reply] if isinstance(reply, list) else [str(reply)]
    if len(answers) != len(questions):
        questions, answers = [" ".join(questions)], [" ".join(answers)]
    new_pairs = [{"question": q, "answer": a} for q, a in zip(questions, answers, strict=True)]
    return {
        "clarification_qa": state["clarification_qa"] + new_pairs,
        "clarify_rounds": state["clarify_rounds"] + 1,
    }
