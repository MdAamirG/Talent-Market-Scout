"""Clean the postings and write the brief. Analysis and insights arrive in Phase 2."""

from scout.nodes.trace import logged
from scout.schemas import MarketBrief, RunNotes
from scout.state import ScoutState


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


@logged
def dedupe_filter(state: ScoutState) -> dict:
    """The same advert turns up across searches and reposts, which would inflate every count."""
    seen_ids: set[tuple] = set()
    seen_adverts: set[tuple] = set()
    unique = []
    for posting in state.get("raw_postings", []):
        by_id = (posting["source"], posting["id"])
        city = posting["area"][-1] if posting["area"] else posting["location"]
        advert = (_norm(posting["title"]), _norm(posting["company"]), _norm(city))
        if by_id in seen_ids or advert in seen_adverts:
            continue
        seen_ids.add(by_id)
        seen_adverts.add(advert)
        unique.append(posting)
    return {"postings": unique}


@logged
def write_brief(state: ScoutState) -> dict:
    """Counts only for now, computed in Python. No data is a valid result, not a crash."""
    request = state["hiring_request"]
    place = request["location"] or request["country_code"].upper()
    count = len(state["postings"])
    if count:
        summary = (
            f"{count} unique postings collected for {request['role']} in {place}. "
            f"The largest single search matched {state['total_available']}."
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
            total_available=state.get("total_available"),
            fetch_attempts=state["fetch_attempts"],
            searches=state.get("searches", []),
            replay_misses=state.get("replay_misses", []),
            errors=state.get("errors", []),
        ),
    )
    return {"brief": brief.model_dump()}
