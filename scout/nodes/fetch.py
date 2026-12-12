"""Plan the search, then let the model call the jobs tool within limits Python enforces."""

import json
import logging
import math

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES, RemoveMessage
from langgraph.prebuilt import ToolNode
from langgraph.types import Send
from pydantic import ValidationError

from scout import llm, metrics, recorder, relevance
from scout.nodes.analyse import batches
from scout.nodes.trace import logged
from scout.schemas import Broadening, SearchPlan
from scout.state import ScoutState
from scout.tools import (
    CATEGORIES,
    RESULTS_PER_PAGE,
    SOURCE,
    saved_search_lines,
    search_jobs,
    search_params,
)

logger = logging.getLogger("scout.graph")
MAX_SEARCHES = 4  # per round, unless the target needs more pages than that
MAX_ROUNDS = 3  # the first fetch and at most two retries
MAX_IDLE_TURNS = 2  # one chance to choose again after a turn that ran nothing
ALREADY_SEARCHED = "Already searched: see earlier result."
FILTERS = ("what_exclude", "category")
# What a model may write as the place when it means the whole country.
WHOLE_COUNTRY = {
    "in": {"india"},
    "us": {"us", "usa", "united states"},
    "gb": {"uk", "united kingdom"},
}
_tool_node = ToolNode([search_jobs])

PLAN_SYSTEM = """You plan a job-board search. Give the job title asked for, plus up to 3 other
titles employers use for exactly the same job, most common first; the place to search; and its
two-letter country code. Never list a neighbouring job: every posting with a listed title will be
counted as the job asked for. For example, a Business Analyst is not a Data Analyst."""

BROADEN_SYSTEM = """A job-board search found too few postings. Suggest up to 3 more job titles for
the same job: close synonyms only, never a different job. If the place is a city, also name the
state or region that contains it; leave that empty if the place is a state, region or country."""

AGENT_SYSTEM = """You collect job postings with the search_jobs tool. Live searches are costly.
You may make at most {cap} searches in this round. Stop when the relevant count reaches {target};
each tool reply tells you how far you are.
The place and the age of postings come from the plan and are set for you: you choose the title,
the page and the filters.
Order: page 1 of the first title variant, then page 1 of the other variants, then deeper pages.
Ask for a deeper page only if the match count shows there are more results. Never repeat a search.
Make the first search with only title, place and age. Later you may use what_exclude to drop
obvious noise, or category if a title is ambiguous. Categories: {categories}.
When you have enough, reply with one short sentence and no tool call."""


def search_cap(target: int, lowered_to: int | None = None) -> int:
    """Searches allowed in one round: 4, or enough pages for a large target."""
    cap = math.ceil(target / RESULTS_PER_PAGE) + 1 if target > 200 else MAX_SEARCHES
    return min(cap, lowered_to or cap)


def settle_place(where: str, country: str) -> str:
    """The place every search will send. Replay matches exact text, so prefer a saved spelling."""
    if where.strip().lower() in WHOLE_COUNTRY.get(country, set()):
        return ""
    if where and not recorder.live_mode():
        for saved in recorder.saved_searches(SOURCE):
            same = saved["country"] == country and saved["where"]
            if same and relevance.same_place(saved["where"], where):
                return saved["where"]
    return where


@logged
def plan_search(state: ScoutState) -> dict:
    """Decide what to search for before spending any API calls."""
    calls: list[dict] = []
    messages = [
        ("system", PLAN_SYSTEM),
        ("human", f"Hiring need: {state['hiring_request']}\nAssumed: {state['assumptions']}"),
    ]
    plan: SearchPlan = llm.ask(llm.structured(SearchPlan), messages, "plan_search", calls)
    plan.target_n = state["target_n"]  # a run setting, not the model's choice
    plan.max_days_old, plan.state = 30, ""  # both are changed only by broadening
    plan.country = plan.country.lower()  # the model sometimes answers "IN"
    plan.where = settle_place(plan.where, plan.country)
    logger.info("   plan=%s", plan.model_dump())
    return {"search_plan": plan.model_dump(), "models_used": calls}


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
    tried = state.get("searches", []) + state.get("replay_misses", [])
    if tried:
        human += "\nAlready searched, do not repeat:\n" + "\n".join(f"- {line}" for line in tried)
    return [SystemMessage(system), HumanMessage(human)]


@logged
def fetch_agent(state: ScoutState) -> dict:
    """One model turn: it either asks for searches or says it is done."""
    opening: list = []
    update: dict = {}
    if not state.get("messages"):  # an empty conversation means a new round
        opening = _opening(state)
        update = {
            "fetch_attempts": state["fetch_attempts"] + 1,
            "round_searches": 0,
            "idle_turns": 0,
        }
    history = state.get("messages", []) + opening
    calls: list[dict] = []
    reply = llm.ask(llm.chat_with_tools([search_jobs]), history, "fetch_agent", calls)
    return update | {"messages": opening + [reply], "models_used": calls}


def route_after_agent(state: ScoutState) -> str:
    """Run the requested searches, or move on if the model asked for none."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "dedupe_filter"


def _area(params: dict) -> str:
    return params.get("location1") or params["where"] or params["country"].upper()


def _same(left: str, right: str) -> bool:
    return " ".join(left.lower().split()) == " ".join(right.lower().split())


def _wanted(state: ScoutState) -> list[str]:
    """The titles that make a posting relevant: the role asked for and the plan's variants."""
    return [state["hiring_request"]["role"], *state["search_plan"]["title_variants"]]


def _place_args(plan: dict) -> dict:
    """The place and age window are the broadening levers, so they always come from the plan."""
    args = {
        "where": plan["where"],
        "country": plan["country"],
        "max_days_old": plan["max_days_old"],
        "location0": "",
        "location1": "",
    }
    if plan["state"]:
        args |= {"where": "", "location0": relevance.COUNTRY_NAMES[plan["country"]]}
        args["location1"] = plan["state"]
    return args


def _is_headline(params: dict, state: ScoutState) -> bool:
    """The demand figure: round one (the place asked for, 30 days), main title, unfiltered."""
    return (
        state["fetch_attempts"] == 1
        and not any(key in params for key in FILTERS)
        and _same(params["title_only"], state["search_plan"]["title_variants"][0])
    )


def _search_key(args: dict) -> str | None:
    """The request these arguments would send, or None if the tool would reject them."""
    try:
        checked = search_jobs.args_schema.model_validate(args)  # fills in the defaults
    except ValidationError:
        return None
    return json.dumps(recorder.canonical(search_params(**checked.model_dump())))


@logged
def tools(state: ScoutState) -> dict:
    """Run the searches one at a time, apply the limits and tally what came back.

    One at a time because the call ledger is a file that is read and then rewritten.
    """
    target = state["target_n"]
    cap = search_cap(target, state.get("max_searches"))
    wanted = _wanted(state)
    made, relevant = state["round_searches"], state["relevant_count"]
    headline, captured_at = state.get("headline_count"), state.get("captured_at", "")
    replies, results, postings, totals = [], [], [], []
    done_before, new_keys = set(state.get("searched", [])), []

    for call in state["messages"][-1].tool_calls:
        if made >= cap or relevant >= target:
            # Every tool call needs a reply, or the next model turn is rejected.
            reason = (
                "the target is reached" if relevant >= target else "the search limit is reached"
            )
            replies.append(ToolMessage(f"Skipped: {reason}.", tool_call_id=call["id"]))
            continue
        args = call["args"] | _place_args(state["search_plan"])
        if state["fetch_attempts"] == 1 and made == 0:
            # The first search stays unfiltered so that its total is a clean demand figure.
            args = {key: value for key, value in args.items() if key not in FILTERS}
        key = _search_key(args)
        if key in done_before or key in new_keys:
            # Not run and not counted: it would only spend a call on postings we already have.
            replies.append(ToolMessage(ALREADY_SEARCHED, tool_call_id=call["id"]))
            continue
        if key:
            new_keys.append(key)
        call = call | {"args": args}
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
        "idle_turns": 0 if made > state["round_searches"] else state.get("idle_turns", 0) + 1,
        "searched": new_keys,
        "relevant_count": relevant,
        "headline_count": headline,
        "total_counts": totals,
        "captured_at": captured_at,
        "searches": [r["search"] for r in results if r["status"] in ("live", "replay")],
        "replay_misses": [r["search"] for r in results if r["status"] == "miss"],
        "errors": [f"{r['search']}: {r['error']}" for r in results if r["status"] == "error"],
    }


def route_after_tools(state: ScoutState) -> str:
    """End the round at the target or the search limit, or when the model stops finding new ones."""
    cap = search_cap(state["target_n"], state.get("max_searches"))
    done = (
        state["relevant_count"] >= state["target_n"]
        or state["round_searches"] >= cap
        or state["idle_turns"] >= MAX_IDLE_TURNS
    )
    return "dedupe_filter" if done else "fetch_agent"


@logged
def dedupe_filter(state: ScoutState) -> dict:
    """Keep the relevant adverts once each, before anything is counted."""
    unique = relevance.dedupe(state.get("raw_postings", []))
    relevant, excluded = relevance.split_relevant(unique, _wanted(state))
    return {
        "postings": relevant,
        "relevant_count": len(relevant),
        "excluded_count": len(excluded),
        "excluded_titles": list(dict.fromkeys(p["title"] for p in excluded))[:5],
    }


def route_after_filter(state: ScoutState) -> str | list[Send]:
    """The enough-or-broaden edge (at most two retries), then one Send per batch."""
    postings = state["postings"]
    if len(postings) < metrics.ENOUGH and state["fetch_attempts"] < MAX_ROUNDS:
        return "broaden_plan"
    if not postings:
        return "compute_metrics"  # an empty list of Sends would end the run with no brief
    return [Send("analyse_batch", {"batch": batch}) for batch in batches(postings)]


def widen(plan: dict, retry: int, suggestion: Broadening) -> tuple[dict, str]:
    """Apply the fixed lever for this retry and say what changed, for the run notes."""
    known = {title.lower() for title in plan["title_variants"]}
    extra = [title for title in suggestion.extra_titles if title.lower() not in known][:3]
    plan = plan | {"title_variants": plan["title_variants"] + extra}
    titles = f"added titles {', '.join(extra)}" if extra else "no new titles"
    if retry == 1:
        return plan | {"max_days_old": 90}, f"{titles}; posting age 30 -> 90 days"

    place = plan["where"]
    if not place:
        return plan, f"{titles}; the search was already country-wide"
    state = suggestion.containing_state.strip()
    if state and not _same(state, place) and plan["country"] in relevance.COUNTRY_NAMES:
        return plan | {"where": "", "state": state}, f"{titles}; widened {place} to {state}"
    country = relevance.COUNTRY_NAMES.get(plan["country"], plan["country"].upper())
    return plan | {"where": ""}, f"{titles}; widened {place} to {country}"


@logged
def broaden_plan(state: ScoutState) -> dict:
    """Too few postings: change the plan, then start a fresh fetch conversation."""
    plan, retry = state["search_plan"], state["fetch_attempts"]
    human = (
        f"Role: {state['hiring_request']['role']}\n"
        f"Place: {plan['where'] or 'the whole country'} (country code {plan['country']})\n"
        f"Titles tried: {', '.join(plan['title_variants'])}\n"
        f"Relevant postings so far: {len(state['postings'])}, needed: {metrics.ENOUGH}"
    )
    calls: list[dict] = []
    messages = [("system", BROADEN_SYSTEM), ("human", human)]
    suggestion = llm.ask(llm.structured(Broadening), messages, "broaden_plan", calls)
    plan, change = widen(plan, retry, suggestion)
    logger.info("   retry %d: %s", retry, change)
    return {
        "search_plan": plan,
        "widenings": [f"Retry {retry}: {change}."],
        "messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES)],
        "models_used": calls,
    }
