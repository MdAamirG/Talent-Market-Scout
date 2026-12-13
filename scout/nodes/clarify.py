"""Understand the request, pausing to ask the recruiter only when we have to."""

import logging

from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from scout import currency, fallbacks, llm, metrics, relevance
from scout.nodes.trace import logged
from scout.schemas import ClarityAssessment
from scout.state import ScoutState

logger = logging.getLogger("scout.graph")
MAX_CLARIFY_ROUNDS = 2
DEFAULT_TARGET = 100
FALLBACK_QUESTION = "Which job role, and in which city or country, should I search?"
NO_ROLE = (
    "I could not find a job role in this request. Try, for example, 'Data Analyst, Bangalore'."
)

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


def _preferred_currency(
    store: BaseStore | None, user_id: str, asked: str | None
) -> tuple[str | None, str]:
    """(currency, source). One asked for now is saved; otherwise the saved one is used."""
    # Long-term memory: kept per user across threads, unlike the checkpoint of one run.
    namespace = ("preferences", user_id.replace(".", "_"))  # a namespace label cannot hold "."
    if asked:
        if store:
            store.put(namespace, "currency", {"code": asked})
        return asked, "request"
    saved = store.get(namespace, "currency") if store else None
    code = saved.value.get("code") if saved else None
    return (code, "memory") if code in currency.PER_USD else (None, "")


@logged
def intake(state: ScoutState, runtime: Runtime) -> dict:
    """Start the counters, so later nodes never have to guess whether a field exists."""
    code, source = _preferred_currency(
        runtime.store, state.get("user_id") or "local", state.get("currency")
    )
    return {
        "currency": code,
        "currency_source": source,
        "clarify_rounds": 0,
        "clarification_qa": [],
        "pending_plan": {},
        "plan_rounds": 0,
        "plan_review": None,
        "assumptions": [],
        "stop_reason": "",
        "search_failures": 0,
        "target_n": max(state.get("target_n") or DEFAULT_TARGET, metrics.ENOUGH),
        "fetch_attempts": 0,
        "round_searches": 0,
        "relevant_count": 0,
        "headline_count": None,
    }


def _set_level_aside(request: dict) -> dict:
    """Keep the level out of the role, which is what gets searched."""
    role, level = relevance.split_seniority(request["role"])
    return request | {"role": role, "seniority": request.get("seniority") or level or None}


def _without_model(state: ScoutState, error: Exception) -> dict:
    """No model can judge the request, so read it in Python and go on without asking."""
    request = state.get("hiring_request") or {}
    if not fallbacks.usable_role(request.get("role", "")):
        request = fallbacks.split_request(state["request"]).model_dump()
    request = _set_level_aside(request)
    place = request["location"] or "the whole country"
    assumptions = [
        f"The request was read without a model: role '{request['role']}', place {place}, "
        f"country code {request['country_code']}."
    ]
    if state["clarification_qa"]:
        assumptions.append("Your answers could not be read without a model and were not applied.")
    return {
        "hiring_request": request,
        "assumptions": assumptions,
        "pending_questions": [],
        "stop_reason": "" if fallbacks.usable_role(request["role"]) else NO_ROLE,
        "fallbacks": [fallbacks.note("The clarity check", error, "Python read the request")],
    }


@logged
def assess_clarity(state: ScoutState) -> dict:
    """Parse the request with the model. Python, not the model, enforces the round limit."""
    if recorded := state.get("recorded_clarification"):
        # Asking the model again words the questions differently from what the recruiter saw.
        return recorded | {"pending_questions": [], "stop_reason": ""}
    last_round = state["clarify_rounds"] >= MAX_CLARIFY_ROUNDS
    history = "\n".join(
        f"Q: {qa['question']}\nA: {qa['answer']}" for qa in state["clarification_qa"]
    )
    calls: list[dict] = []
    messages = [
        ("system", SYSTEM + (NO_MORE_QUESTIONS if last_round else "")),
        ("human", f"Request: {state['request']}\n{history}"),
    ]
    try:
        result: ClarityAssessment = llm.ask(
            llm.structured(ClarityAssessment), messages, "assess_clarity", calls
        )
    except Exception as error:  # every model in the chain failed
        return _without_model(state, error) | {"models_used": calls}

    request = result.request
    assumptions = list(result.assumptions)
    questions = [] if result.is_clear or last_round else result.questions[:2] or [FALLBACK_QUESTION]
    stop_reason = ""
    if not questions and not fallbacks.usable_role(request.role):
        request.role = fallbacks.split_request(state["request"]).role
        if fallbacks.usable_role(request.role):
            assumptions.append(f"No role was given, so '{request.role}' from the request is used.")
        else:
            stop_reason = NO_ROLE

    logger.info("   clear=%s questions=%s", not questions, questions)
    return {
        "hiring_request": _set_level_aside(request.model_dump()),
        "assumptions": assumptions,
        "pending_questions": questions,
        "stop_reason": stop_reason,
        "models_used": calls,
    }


def route_after_assess(state: ScoutState) -> str:
    """The clarify-or-skip conditional edge, plus the stop when there is no role."""
    if state["stop_reason"]:
        return "no role"
    return "unclear" if state["pending_questions"] else "clear"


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
