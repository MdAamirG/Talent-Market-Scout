"""Plan the search, then let the model call the jobs tool within limits Python enforces."""

import json
import logging
import math

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES, RemoveMessage
from langgraph.prebuilt import ToolNode
from langgraph.types import Send
from pydantic import ValidationError

from scout import fallbacks, llm, metrics, recorder, relevance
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
MAX_FAILED_SEARCHES = 2  # a failure can cost three live calls, so stop before an outage drains them
PYTHON_CHOICE = "python"  # marks a search that Python chose because the model could not
FILTERS = ("what_exclude", "category")
_tool_node = ToolNode([search_jobs])

PLAN_SYSTEM = """You plan a job-board search. Give the job title asked for, plus up to 3 other
titles employers use for exactly the same job, most common first; the place to search; and its
two-letter country code. Never list a neighbouring job: every posting with a listed title will be
counted as the job asked for. For example, a Business Analyst is not a Data Analyst, and a Branch
Manager is not a General Manager. If the job names a technology, every title must name it too: a
Systems Engineer is not a Rust Developer. If you know no other name, give only the one asked for."""

BROADEN_SYSTEM = """A job-board search found too few postings. Suggest up to 3 more job titles for
the same job: close synonyms only, never a different job, and none already tried. A technology named
in the job title must be in every synonym. Suggest none if there is no true synonym. If the place is
a city, also name the state or region that contains it; leave that empty if the place is a state,
region or country."""

AGENT_SYSTEM = """You collect job postings with the search_jobs tool. Live searches are costly.
You may make at most {cap} searches in this round. Stop when the relevant count reaches {target};
each tool reply tells you how far you are.
The place and the age of postings come from the plan and are set for you: you choose the title,
the page and the filters.
Order: page 1 of the first title variant; then its next pages, for as long as a reply says it has
more results; only then page 1 of the other variants. Never repeat a search.
Make the first search with only title, place and age. Later you may use what_exclude to drop
obvious noise, or category if a title is ambiguous. Categories: {categories}.
When you have enough, reply with one short sentence and no tool call."""


def search_cap(target: int, lowered_to: int | None = None) -> int:
    """Searches allowed in one round: 4, or enough pages for a large target."""
    cap = math.ceil(target / RESULTS_PER_PAGE) + 1 if target > 200 else MAX_SEARCHES
    return min(cap, lowered_to or cap)


def bare_titles(titles: list[str]) -> list[str]:
    """The titles without level words, each once, in the order given."""
    unique = {}
    for title in titles:
        bare = relevance.split_seniority(title)[0]
        unique.setdefault(_name(bare), bare)
    return list(unique.values())


def settle_place(where: str, country: str) -> str:
    """The place every search will send. Replay matches exact text, so prefer a saved spelling."""
    if where.strip().lower() in relevance.WHOLE_COUNTRY.get(country, set()):
        return ""
    if where and not recorder.live_mode():
        for saved in recorder.saved_searches(SOURCE):
            same = saved["country"] == country and saved["where"]
            if same and relevance.same_place(saved["where"], where):
                # Replay ignores case, and saved text is lower case: take it only for an alias.
                alias = saved["where"].lower() != where.strip().lower()
                return saved["where"] if alias else where
    return where


@logged
def plan_search(state: ScoutState) -> dict:
    """Decide what to search for before spending any API calls."""
    calls: list[dict] = []
    need = {k: v for k, v in state["hiring_request"].items() if k != "seniority"}
    messages = [
        ("system", PLAN_SYSTEM),
        ("human", f"Hiring need: {need}\nAssumed: {state['assumptions']}"),
    ]
    notes: list[str] = []
    try:
        plan: SearchPlan = llm.ask(llm.structured(SearchPlan), messages, "plan_search", calls)
    except Exception as error:
        plan = fallbacks.template_plan(state["hiring_request"])
        notes.append(fallbacks.note("Planning", error, "the role and place as asked were searched"))
    plan.title_variants = bare_titles(plan.title_variants or [state["hiring_request"]["role"]])
    plan.target_n = state["target_n"]  # a run setting, not the model's choice
    plan.max_days_old, plan.state = 30, ""  # both are changed only by broadening
    plan.country = plan.country.lower()  # the model sometimes answers "IN"
    plan.where = settle_place(plan.where, plan.country)
    city = plan.where and plan.where_is_city
    plan.radius_km = relevance.CITY_RADIUS_KM if city else 0  # kept when broadening
    logger.info("   plan=%s", plan.model_dump())
    update = {"search_plan": plan.model_dump(), "models_used": calls, "fallbacks": notes}
    if state.get("approve_plan"):
        role = state["hiring_request"]["role"]
        update["pending_plan"] = for_review(update["search_plan"], role)
    return update


def for_review(plan: dict, role: str, problem: str = "") -> dict:
    """The plan as the recruiter is shown it. `problem` says why the last edits were refused."""
    return {
        "role": role,
        "titles": plan["title_variants"],
        "area": _area(_place_args(plan)),
        "radius_km": plan["radius_km"] if plan["where"] else 0,
        "max_days_old": plan["max_days_old"],
        "target_n": plan["target_n"],
        "problem": problem,
    }


def route_after_plan(state: ScoutState) -> str:
    """The approve-or-search conditional edge."""
    return "approve first" if state.get("approve_plan") else "no approval"


def _removed(state: ScoutState) -> set[str]:
    """Titles the recruiter took out of the plan: nothing may bring them back."""
    return {_name(t) for t in (state.get("plan_review") or {}).get("titles_removed", [])}


def _name(title: str) -> str:
    """A title as compared for "already searched": the same words make the same search."""
    return " ".join(title.lower().split())


def _found_nothing(state: ScoutState) -> set[str]:
    """Titles with no posting at all. A filtered zero proves nothing about the title."""
    totals = state.get("total_counts", [])
    return {_name(c["title"]) for c in totals if c["count"] == 0 and not c["filtered"]}


def _untried(state: ScoutState) -> list[str]:
    """Planned titles never searched, broadest first: every word must match, so fewer find more."""
    tried = {_name(json.loads(key)["title_only"]) for key in state.get("searched", [])}
    titles = [t for t in state["search_plan"]["title_variants"] if _name(t) not in tried]
    return sorted(titles, key=lambda t: len(relevance.title_words(t)))


def _retry_titles(state: ScoutState) -> list[str]:
    """Titles a retry may start with, best first: the untried ones, then tried ones that found
    something, whose search with the wider settings is new."""
    plan, searched = state["search_plan"], set(state.get("searched", []))
    untried, empty = _untried(state), _found_nothing(state)
    again = [
        t
        for t in plan["title_variants"]
        if t not in untried
        and _name(t) not in empty
        and _search_key({"title": t} | _place_args(plan)) not in searched
    ]
    return untried + again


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
    if state["fetch_attempts"] > 1:
        human += f"\nThis is a retry: its first search is for '{_retry_titles(state)[0]}'."
        if dead := _found_nothing(state):
            human += f"\nThese titles found nothing, do not search them: {', '.join(sorted(dead))}."
    if removed := _removed(state):
        human += f"\nThe recruiter removed these titles, do not search them: {sorted(removed)}."
    tried = state.get("searches", []) + state.get("replay_misses", [])
    if tried:
        human += "\nAlready searched, do not repeat:\n" + "\n".join(f"- {line}" for line in tried)
    return [SystemMessage(system), HumanMessage(human)]


@logged
def fetch_agent(state: ScoutState) -> dict:
    """One model turn: it either asks for searches or says it is done."""
    opening: list = []
    update: dict = {}
    new_round = not state.get("messages")  # broaden_plan empties the conversation
    if new_round:
        update = {
            "fetch_attempts": state["fetch_attempts"] + 1,
            "round_searches": 0,
            "idle_turns": 0,
        }
        state = state | update
    retry = state["fetch_attempts"] - 1
    if new_round and retry and not _retry_titles(state):
        note = f"Retry {retry}: every title had already found nothing, so none was searched."
        messages = [AIMessage(content="Nothing left to search.")]
        return update | {"messages": messages, "widenings": [note]}
    if new_round:
        opening = _opening(state)
    history = state.get("messages", []) + opening
    calls: list[dict] = []
    notes: list[str] = []
    try:
        reply = llm.ask(llm.chat_with_tools([search_jobs]), history, "fetch_agent", calls)
    except Exception as error:
        reply = _python_search(state)
        action = (
            f"Python searched page 1 of '{reply.tool_calls[0]['args']['title']}'"
            if reply.tool_calls
            else "no search was left to make"
        )
        notes.append(fallbacks.note("The search model", error, action))
    if new_round and retry and not reply.tool_calls and _untried(state):
        reply = _python_search(state)  # the new title is searched even if the model says done
    return update | {"messages": opening + [reply], "models_used": calls, "fallbacks": notes}


def _python_search(state: ScoutState) -> AIMessage:
    """Page 1 of the first planned title not yet searched, sent through `tools` like any other."""
    plan = state["search_plan"]
    titles = _retry_titles(state) if state["fetch_attempts"] > 1 else plan["title_variants"]
    for title in titles:
        if _search_key({"title": title} | _place_args(plan)) not in state.get("searched", []):
            call = {"name": search_jobs.name, "args": {"title": title}, "id": f"python-{title}"}
            return AIMessage(content="", tool_calls=[call], name=PYTHON_CHOICE)
    return AIMessage(content="Nothing left to search.")


def route_after_agent(state: ScoutState) -> str:
    """Run the requested searches, or move on if the model asked for none."""
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "dedupe_filter"


def _area(params: dict) -> str:
    if params.get("distance"):
        return f"within {params['distance']} km of {params['where']}"
    country = relevance.COUNTRY_NAMES.get(params["country"], params["country"].upper())
    return params.get("location1") or params["where"] or country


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
        "distance": plan["radius_km"] if plan["where"] else 0,
    }
    # A state, asked for or widened to, is named to Adzuna as an area: it has no useful centre.
    state = plan["state"] or ("" if plan["where_is_city"] else plan["where"])
    if state and plan["country"] in relevance.COUNTRY_NAMES:
        args |= {"where": "", "distance": 0}
        args["location0"] = relevance.COUNTRY_NAMES[plan["country"]]
        args["location1"] = state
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
    failures, gave_up = state.get("search_failures", 0), []
    retrying = state["fetch_attempts"] > 1
    choices = _retry_titles(state) if retrying else []
    dead = _found_nothing(state) if retrying else set()
    removed = _removed(state)

    for call in state["messages"][-1].tool_calls:
        down = failures >= MAX_FAILED_SEARCHES
        if made >= cap or relevant >= target or down:
            # Every tool call needs a reply, or the next model turn is rejected.
            reason = "the search limit is reached"
            if down or relevant >= target:
                reason = "searches are failing" if down else "the target is reached"
            replies.append(ToolMessage(f"Skipped: {reason}.", tool_call_id=call["id"]))
            continue
        args = call["args"] | _place_args(state["search_plan"])
        if "title" in args:
            args["title"] = relevance.split_seniority(args["title"])[0]
        if state["fetch_attempts"] == 1 and made == 0:
            # The first search stays unfiltered so that its total is a clean demand figure.
            args = {key: value for key, value in args.items() if key not in FILTERS}
        set_title = ""
        if choices and made == 0:
            # Set by Python, like the place: a retry must try something new, and the model
            # has repeated a title that found nothing.
            if _name(args.get("title", "")) != _name(choices[0]):
                set_title = f" The program set the title to '{choices[0]}': a retry starts with it."
            args = {k: v for k, v in args.items() if k not in FILTERS}
            args |= {"title": choices[0], "page": 1}
        elif _name(args.get("title", "")) in removed:
            skipped = f"Skipped: the recruiter removed '{args['title']}' from the plan."
            replies.append(ToolMessage(skipped, tool_call_id=call["id"]))
            continue
        elif _name(args.get("title", "")) in dead:
            skipped = f"Skipped: '{args['title']}' found nothing in an earlier round."
            replies.append(ToolMessage(skipped, tool_call_id=call["id"]))
            continue
        key = _search_key(args)
        if key in done_before or key in new_keys:
            # Not run and not counted: it would only spend a call on postings we already have.
            logger.info("   already searched, not repeated: %s", args.get("title"))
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
        if result["status"] == "error":
            failures += 1
            if failures == MAX_FAILED_SEARCHES:
                gave_up.append(f"Searching stopped after {failures} failed searches.")
        if result["status"] not in ("live", "replay"):
            continue

        params = result["params"]
        plan = state["search_plan"]
        # Not moved to a state or the whole country: retries that only add titles or days count.
        asked = state["hiring_request"]["location"]
        original = not plan["state"] and bool(plan["where"] or not asked)
        tags = {
            "fetch_round": state["fetch_attempts"],
            "search_area": _area(params),
            "original_area": original,
        }
        postings += [posting | tags for posting in result["postings"]]
        captured_at = max(captured_at, result["captured_at"])
        unique = relevance.dedupe(state.get("raw_postings", []) + postings)
        relevant = len(relevance.split_relevant(unique, wanted)[0])
        reply.content += f" Relevant so far: {relevant} of target {target}.{set_title}"
        page = params["page"]
        if (result["total"] or 0) > page * RESULTS_PER_PAGE:
            reply.content += f" Page {page + 1} of this title has more results."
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
        "search_failures": failures,
        "relevant_count": relevant,
        "headline_count": headline,
        "total_counts": totals,
        "captured_at": captured_at,
        "searches": [r["search"] for r in results if r["status"] in ("live", "replay")],
        "replay_misses": [r["search"] for r in results if r["status"] == "miss"],
        "not_run": [r["search"] for r in results if r["status"] == "budget"],
        "errors": [f"{r['search']}: {r['error']}" for r in results if r["status"] == "error"]
        + gave_up,
    }


def route_after_tools(state: ScoutState) -> str:
    """End the round at the target or the search limit, or when another turn cannot help."""
    last_turn = next(m for m in reversed(state["messages"]) if isinstance(m, AIMessage))
    cap = search_cap(state["target_n"], state.get("max_searches"))
    done = (
        state["relevant_count"] >= state["target_n"]
        or state["round_searches"] >= cap
        or state["idle_turns"] >= MAX_IDLE_TURNS
        or state["search_failures"] >= MAX_FAILED_SEARCHES
        or last_turn.name == PYTHON_CHOICE  # the model that just failed is not asked again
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
    can_search = state["search_failures"] < MAX_FAILED_SEARCHES
    if len(postings) < metrics.ENOUGH and state["fetch_attempts"] < MAX_ROUNDS and can_search:
        return "too few"
    if not postings:
        return "no postings"  # an empty list of Sends would end the run with no brief
    return [Send("analyse_batch", {"batch": batch}) for batch in batches(postings)]


def widen(
    plan: dict, retry: int, suggestion: Broadening, removed: set[str] | None = None
) -> tuple[dict, str]:
    """Apply the fixed lever for this retry and say what changed, for the run notes."""
    known = {_name(title) for title in plan["title_variants"]} | (removed or set())
    extra = [t for t in bare_titles(suggestion.extra_titles) if _name(t) not in known][:3]
    plan = plan | {"title_variants": plan["title_variants"] + extra}
    titles = f"added titles {', '.join(extra)}" if extra else "no new titles"
    if retry == 1:
        return plan | {"max_days_old": 90}, f"{titles}; posting age 30 -> 90 days"

    place = plan["where"]
    if not place:
        return plan, f"{titles}; the search was already country-wide"
    state = suggestion.containing_state.strip() if plan["where_is_city"] else ""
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
    notes: list[str] = []
    try:
        suggestion = llm.ask(llm.structured(Broadening), messages, "broaden_plan", calls)
    except Exception as error:  # widen without new titles, using what the postings say
        state_name = fallbacks.parent_area(state["postings"], plan["where"]) if retry == 2 else ""
        suggestion = Broadening(extra_titles=[], containing_state=state_name)
        notes.append(fallbacks.note("Naming wider searches", error, "no titles were added"))
    plan, change = widen(plan, retry, suggestion, _removed(state))
    logger.info("   retry %d: %s", retry, change)
    return {
        "search_plan": plan,
        "widenings": [f"Retry {retry}: {change}."],
        "messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES)],
        "models_used": calls,
        "fallbacks": notes,
    }
