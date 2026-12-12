"""The graph's shared state.

Values are plain dicts and lists (dumped Pydantic models) so the checkpointer can save them
without custom serialisation. Fields with a reducer are appended to; the rest are overwritten.
"""

import operator
from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class ScoutState(TypedDict, total=False):
    request: str  # the hiring request exactly as typed
    hiring_request: dict  # HiringRequest: role, location, country_code, seniority
    pending_questions: list[str]  # what ask_user will show; empty once the request is clear
    clarification_qa: list[dict]  # [{question, answer}] across all rounds
    clarify_rounds: int  # pauses so far, at most 2
    assumptions: list[str]  # what we filled in without being told
    search_plan: dict  # SearchPlan
    fetch_attempts: int  # fetch rounds started
    messages: Annotated[list[AnyMessage], add_messages]  # the fetch agent's tool conversation
    raw_postings: Annotated[list[dict], operator.add]  # every Posting returned, with duplicates
    postings: list[dict]  # deduplicated Postings
    total_available: int | None  # largest match count any single search reported
    searches: Annotated[list[str], operator.add]  # searches that returned data
    replay_misses: Annotated[list[str], operator.add]  # searches with no saved response
    errors: Annotated[list[str], operator.add]  # failed searches, shown in run notes
    brief: dict  # MarketBrief
