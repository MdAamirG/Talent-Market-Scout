"""Clean the postings and write the brief. Analysis and insights arrive in Phase 2."""

from scout import relevance
from scout.nodes.trace import logged
from scout.schemas import MarketBrief, RunNotes
from scout.state import ScoutState


@logged
def dedupe_filter(state: ScoutState) -> dict:
    """The same advert turns up across searches and reposts, which would inflate every count."""
    return {"postings": relevance.dedupe(state.get("raw_postings", []))}


@logged
def write_brief(state: ScoutState) -> dict:
    """Counts only for now, computed in Python. No data is a valid result, not a crash."""
    request = state["hiring_request"]
    place = request["location"] or request["country_code"].upper()
    count = len(state["postings"])
    if count:
        summary = (
            f"{count} unique postings collected for {request['role']} in {place}. "
            f"Matches reported for the main title: {state['headline_count']}."
        )
    else:
        summary = f"No data: no postings were collected for {request['role']} in {place}."
    brief = MarketBrief(
        summary=summary,
        run_notes=RunNotes(
            questions_asked=[qa["question"] for qa in state["clarification_qa"]],
            answers_given=[qa["answer"] for qa in state["clarification_qa"]],
            assumptions=state["assumptions"],
            postings_analysed=count,
            target_n=state["target_n"],
            headline_count=state.get("headline_count"),
            total_counts=state.get("total_counts", []),
            fetch_attempts=state["fetch_attempts"],
            searches=state.get("searches", []),
            replay_misses=state.get("replay_misses", []),
            errors=state.get("errors", []),
        ),
    )
    return {"brief": brief.model_dump()}
