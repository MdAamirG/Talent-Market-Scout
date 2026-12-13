"""The optional second pause: the recruiter checks the search plan before anything is searched.

The title variants decide which adverts count as the job asked for, and the model picks them, so
this is where a drifted title can be removed.
"""

from langgraph.types import interrupt

from scout import metrics, relevance
from scout.nodes import fetch
from scout.nodes.trace import logged
from scout.state import ScoutState

MAX_PLAN_ROUNDS = 2  # the pause, and one more if the edits could not be used


@logged
def review_plan(state: ScoutState) -> dict:
    """Pause with the plan on show. This node re-runs on resume, so it does no other work.

    Resume with {"titles": [...], "target_n": n}. Never {}: LangGraph reads an empty dict as
    "no answer" and pauses again.
    """
    reply = interrupt({"plan": state["pending_plan"]})
    return {"plan_reply": reply, "plan_rounds": state["plan_rounds"] + 1}


def check_edits(reply: dict, plan: dict) -> tuple[list[str], int, str]:
    """The edited titles and target, and what is wrong with them ("" if nothing is)."""
    given = reply.get("titles", plan["title_variants"])
    # A level on its own ("Senior") is left with no job words, so it is not a title.
    titles = [
        title
        for title in fetch.bare_titles([str(title) for title in given])
        if relevance.title_words(relevance.LEVEL_WORDS.sub(" ", title))
    ]
    try:
        target = int(reply.get("target_n", plan["target_n"]))
    except (TypeError, ValueError):
        target = 0
    problems = []
    if not titles:
        problems.append("keep or add at least one job title")
    if target < metrics.ENOUGH:
        problems.append(f"the target must be a whole number of at least {metrics.ENOUGH}")
    return titles, target, " and ".join(problems)


def _missing(titles: list[str], others: list[str]) -> list[str]:
    """The titles that are not among the others, ignoring case."""
    known = {title.lower() for title in others}
    return [title for title in titles if title.lower() not in known]


@logged
def apply_plan(state: ScoutState) -> dict:
    """Validate the edits in Python: use them, ask once more, or keep the original plan."""
    plan = state["search_plan"]
    reply = state["plan_reply"] if isinstance(state["plan_reply"], dict) else {}
    titles, target, problem = check_edits(reply, plan)
    if problem and state["plan_rounds"] < MAX_PLAN_ROUNDS:
        return {"pending_plan": fetch.for_review(plan, state["hiring_request"]["role"], problem)}
    assumptions = state["assumptions"]
    if problem:
        titles, target = plan["title_variants"], plan["target_n"]
        note = f"The plan edits could not be used ({problem}), so the original plan was searched."
        assumptions = assumptions + [note]
    approved = plan | {"title_variants": titles, "target_n": target}
    shown = fetch.for_review(approved, state["hiring_request"]["role"])
    review = {key: shown[key] for key in ("titles", "area", "radius_km", "max_days_old")}
    review |= {
        "target_n": target,
        "target_planned": plan["target_n"],
        "titles_added": _missing(titles, plan["title_variants"]),
        "titles_removed": _missing(plan["title_variants"], titles),
        "edits_rejected": bool(problem),
    }
    return {
        "search_plan": approved,
        "target_n": target,
        "pending_plan": {},
        "plan_review": review,
        "assumptions": assumptions,
    }


def route_after_apply(state: ScoutState) -> str:
    """Back to the pause while the edits are unusable, otherwise on to the search."""
    return "edits invalid" if state["pending_plan"] else "plan settled"
