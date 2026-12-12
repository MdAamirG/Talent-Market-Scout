"""Plan the search, then let the model call the jobs tool."""

import logging

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.prebuilt import ToolNode

from scout import llm
from scout.nodes.trace import logged
from scout.schemas import SearchPlan
from scout.state import ScoutState
from scout.tools import search_jobs

logger = logging.getLogger("scout.graph")
MAX_TOOL_CALLS = 6
_tool_node = ToolNode([search_jobs])

PLAN_SYSTEM = """You plan a job-board search. Give 2 to 4 job title variants, the most common first,
the place to search and its two-letter country code. Use max_days_old=30 unless the role is rare."""

AGENT_SYSTEM = f"""You collect job postings with the search_jobs tool.
Searches are limited and costly, so use as few as you can: usually 2 or 3, never more than
{MAX_TOOL_CALLS}. Aim for about 100 postings. Start with the first title variant, page 1.
Ask for page 2 only if the match count is above 50. Never repeat a search.
When you have enough, reply with one short sentence and no tool call."""


@logged
def plan_search(state: ScoutState) -> dict:
    """Decide what to search for before spending any API calls."""
    plan: SearchPlan = llm.structured(SearchPlan).invoke(
        [
            ("system", PLAN_SYSTEM),
            ("human", f"Hiring need: {state['hiring_request']}\nAssumed: {state['assumptions']}"),
        ]
    )
    logger.info("   plan=%s", plan.model_dump())
    return {"search_plan": plan.model_dump()}


@logged
def fetch_agent(state: ScoutState) -> dict:
    """One model turn: it either asks for searches or says it is done."""
    opening = []
    update: dict = {}
    if not state.get("messages"):
        opening = [
            SystemMessage(AGENT_SYSTEM),
            HumanMessage(f"Search plan: {state['search_plan']}"),
        ]
        update["fetch_attempts"] = state["fetch_attempts"] + 1
    history = state.get("messages", []) + opening
    reply = llm.chat_with_tools([search_jobs]).invoke(history)
    return update | {"messages": opening + [reply]}


def route_after_agent(state: ScoutState) -> str:
    """Run the requested searches, or move on if the model asked for none."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "dedupe_filter"


def _calls_made(state: ScoutState) -> int:
    return sum(isinstance(m, ToolMessage) for m in state["messages"])


@logged
def tools(state: ScoutState) -> dict:
    """Run the searches through ToolNode, enforce the cap and copy the results into state."""
    calls = state["messages"][-1].tool_calls
    room = max(MAX_TOOL_CALLS - _calls_made(state), 0)
    done = []
    if calls[:room]:
        request = {"messages": [AIMessage(content="", tool_calls=calls[:room])]}
        done = _tool_node.invoke(request)["messages"]
    # Every tool call needs a reply, or the next model turn is rejected.
    skipped = [
        ToolMessage("Skipped: the search limit is reached.", tool_call_id=call["id"])
        for call in calls[room:]
    ]

    results = [m.artifact for m in done if m.artifact]
    found = [a for a in results if a["status"] in ("live", "replay")]
    totals = [a["total"] for a in found if a["total"] is not None]
    if state.get("total_available") is not None:
        totals.append(state["total_available"])
    return {
        "messages": done + skipped,
        "raw_postings": [posting for a in found for posting in a["postings"]],
        "total_available": max(totals, default=None),
        "searches": [a["search"] for a in found],
        "replay_misses": [a["search"] for a in results if a["status"] == "miss"],
        "errors": [f"{a['search']}: {a['error']}" for a in results if a["status"] == "error"],
    }


def route_after_tools(state: ScoutState) -> str:
    """Stop asking the model once the cap is reached."""
    return "dedupe_filter" if _calls_made(state) >= MAX_TOOL_CALLS else "fetch_agent"
