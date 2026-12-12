"""Plan the search, then let the model call the jobs tool within limits Python enforces."""

import logging
import math

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.prebuilt import ToolNode

from scout import llm, recorder, relevance
from scout.nodes.trace import logged
from scout.schemas import SearchPlan
from scout.state import ScoutState
from scout.tools import CATEGORIES, RESULTS_PER_PAGE, saved_search_lines, search_jobs

logger = logging.getLogger("scout.graph")
MAX_SEARCHES = 4  # per round, unless the target needs more pages than that
FILTERS = ("what_exclude", "category")
_tool_node = ToolNode([search_jobs])

PLAN_SYSTEM = """You plan a job-board search. Give 2 to 4 job title variants, the most common first,
the place to search and its two-letter country code. Use max_days_old=30 unless the role is rare."""

AGENT_SYSTEM = """You collect job postings with the search_jobs tool. Live searches are costly.
You may make at most {cap} searches in this round. Stop when the relevant count reaches {target};
each tool reply tells you how far you are.
Order: page 1 of the first title variant, then page 1 of the other variants, then deeper pages.
Ask for a deeper page only if the match count shows there are more results. Never repeat a search.
Make the first search with only title, place and age. Later you may use what_exclude to drop
obvious noise, or category if a title is ambiguous. Categories: {categories}.
When you have enough, reply with one short sentence and no tool call."""


def search_cap(target: int, lowered_to: int | None = None) -> int:
    """Searches allowed in one round: 4, or enough pages for a large target."""
    cap = math.ceil(target / RESULTS_PER_PAGE) + 1 if target > 200 else MAX_SEARCHES
    return min(cap, lowered_to or cap)


@logged
def plan_search(state: ScoutState) -> dict:
    """Decide what to search for before spending any API calls."""
    plan: SearchPlan = llm.structured(SearchPlan).invoke(
        [
            ("system", PLAN_SYSTEM),
            ("human", f"Hiring need: {state['hiring_request']}\nAssumed: {state['assumptions']}"),
        ]
    )
    plan.target_n = state["target_n"]  # a run setting, not the model's choice
    logger.info("   plan=%s", plan.model_dump())
    return {"search_plan": plan.model_dump()}


def _opening(state: ScoutState) -> list:
    """The instructions that start a fetch round, including the plan as it stands now."""
    system = AGENT_SYSTEM.format(
        cap=search_cap(state["target_n"], state.get("max_searches")),
        target=state["target_n"],
        categories=", ".join(CATEGORIES),
    )
    if not recorder.live_mode():
        system += (
            "\nRecorded data only. These searches have saved results; use one only if it matches "
            f"the role and place:\n{saved_search_lines()}"
        )
    human = f"Role: {state['hiring_request']['role']}\nSearch plan: {state['search_plan']}"
    return [SystemMessage(system), HumanMessage(human)]


@logged
def fetch_agent(state: ScoutState) -> dict:
    """One model turn: it either asks for searches or says it is done."""
    opening: list = []
    update: dict = {}
    if not state.get("messages"):  # an empty conversation means a new round
        opening = _opening(state)
        update = {"fetch_attempts": state["fetch_attempts"] + 1, "round_searches": 0}
    history = state.get("messages", []) + opening
    reply = llm.chat_with_tools([search_jobs]).invoke(history)
    return update | {"messages": opening + [reply]}


def route_after_agent(state: ScoutState) -> str:
    """Run the requested searches, or move on if the model asked for none."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "dedupe_filter"


def _area(params: dict) -> str:
    return params.get("location1") or params["where"] or params["country"].upper()


def _same(left: str, right: str) -> bool:
    return " ".join(left.lower().split()) == " ".join(right.lower().split())


def _is_headline(params: dict, state: ScoutState) -> bool:
    """The demand figure: the main title, in the place asked for, 30 days, nothing filtered."""
    plan = state["search_plan"]
    return (
        state["fetch_attempts"] == 1
        and params["max_days_old"] == 30
        and not any(key in params for key in (*FILTERS, "location0"))
        and _same(params["title_only"], plan["title_variants"][0])
        and _same(params["where"], plan["where"])
    )


@logged
def tools(state: ScoutState) -> dict:
    """Run the searches one at a time, apply the limits and tally what came back.

    One at a time because the call ledger is a file that is read and then rewritten.
    """
    target = state["target_n"]
    cap = search_cap(target, state.get("max_searches"))
    wanted = [state["hiring_request"]["role"], *state["search_plan"]["title_variants"]]
    made, relevant = state["round_searches"], state["relevant_count"]
    headline, captured_at = state.get("headline_count"), state.get("captured_at", "")
    replies, results, postings, totals = [], [], [], []

    for call in state["messages"][-1].tool_calls:
        if made >= cap or relevant >= target:
            # Every tool call needs a reply, or the next model turn is rejected.
            reason = (
                "the target is reached" if relevant >= target else "the search limit is reached"
            )
            replies.append(ToolMessage(f"Skipped: {reason}.", tool_call_id=call["id"]))
            continue
        if state["fetch_attempts"] == 1 and made == 0:
            # The first search stays unfiltered so that its total is a clean demand figure.
            call = call | {"args": {k: v for k, v in call["args"].items() if k not in FILTERS}}
        request = {"messages": [AIMessage(content="", tool_calls=[call])]}
        reply = _tool_node.invoke(request)["messages"][0]
        made += 1
        replies.append(reply)
        result = reply.artifact
        if not result:  # the model sent arguments the tool could not accept
            continue
        results.append(result)
        if result["status"] not in ("live", "replay"):
            continue

        params = result["params"]
        tags = {"fetch_round": state["fetch_attempts"], "search_area": _area(params)}
        postings += [posting | tags for posting in result["postings"]]
        captured_at = max(captured_at, result["captured_at"])
        unique = relevance.dedupe(state.get("raw_postings", []) + postings)
        relevant = len(relevance.split_relevant(unique, wanted)[0])
        reply.content += f" Relevant so far: {relevant} of target {target}."
        if result["total"] is not None:
            totals.append(
                {
                    "title": params["title_only"],
                    "area": _area(params),
                    "max_days_old": params["max_days_old"],
                    "count": result["total"],
                    "filtered": any(key in params for key in FILTERS),
                }
            )
            if headline is None and _is_headline(params, state):
                headline = result["total"]

    return {
        "messages": replies,
        "raw_postings": postings,
        "round_searches": made,
        "relevant_count": relevant,
        "headline_count": headline,
        "total_counts": totals,
        "captured_at": captured_at,
        "searches": [r["search"] for r in results if r["status"] in ("live", "replay")],
        "replay_misses": [r["search"] for r in results if r["status"] == "miss"],
        "errors": [f"{r['search']}: {r['error']}" for r in results if r["status"] == "error"],
    }


def route_after_tools(state: ScoutState) -> str:
    """End the round once the target or the search limit is reached."""
    done = state["relevant_count"] >= state["target_n"] or state["round_searches"] >= search_cap(
        state["target_n"], state.get("max_searches")
    )
    return "dedupe_filter" if done else "fetch_agent"
