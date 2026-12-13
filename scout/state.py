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
    # A live run's questions, answers and reading of the request, given to a replay of that run.
    recorded_clarification: dict
    user_id: str  # input: whose saved preferences to read and write
    currency: str | None  # input if asked for; intake fills it from memory otherwise
    currency_source: str  # "request", "memory", or "" when there is no preference
    pending_questions: list[str]  # what ask_user will show; empty once the request is clear
    clarification_qa: list[dict]  # [{question, answer}] across all rounds
    clarify_rounds: int  # pauses so far, at most 2
    assumptions: list[str]  # what we filled in without being told
    stop_reason: str  # set only when there is no job role to search for; ends the run
    target_n: int  # relevant postings to aim for, at least 30
    max_searches: int | None  # lowers the searches allowed per round
    search_plan: dict  # SearchPlan
    approve_plan: bool  # input: pause after planning so the recruiter can edit the plan
    pending_plan: dict  # what review_plan shows; empty once the plan is settled
    plan_reply: dict  # the recruiter's answer to that pause: {titles, target_n}
    plan_rounds: int  # plan pauses so far, at most 2
    plan_review: dict | None  # PlanReview: the approved plan and edits; None if not asked
    fetch_attempts: int  # fetch rounds started
    messages: Annotated[list[AnyMessage], add_messages]  # the fetch agent's tool conversation
    raw_postings: Annotated[list[dict], operator.add]  # every Posting returned, with duplicates
    postings: list[dict]  # the relevant Postings, without duplicates
    excluded_count: int  # postings dropped by the title rule
    excluded_titles: list[str]  # a few examples of them
    widenings: Annotated[list[str], operator.add]  # what each retry changed
    round_searches: int  # searches made in the current round
    idle_turns: int  # model turns in a row that ran no search; two end the round
    searched: Annotated[list[str], operator.add]  # exact requests made, never made again
    search_failures: int  # searches that failed for good; at two, no more are made
    relevant_count: int  # relevant postings so far, after duplicates
    headline_count: int | None  # Adzuna's total for the main title in the place asked for
    total_counts: Annotated[list[dict], operator.add]  # TotalCount of every search
    captured_at: str  # when the newest data used was captured
    searches: Annotated[list[str], operator.add]  # searches that returned data
    replay_misses: Annotated[list[str], operator.add]  # searches with no saved response
    not_run: Annotated[list[str], operator.add]  # searches refused by the live call limit
    errors: Annotated[list[str], operator.add]  # failed searches, shown in run notes
    fallbacks: Annotated[list[str], operator.add]  # steps Python did because a model failed
    # One record per posting, appended by the parallel batches: id, skills, seniority, method
    batch_results: Annotated[list[dict], operator.add]
    # {node, model} for every model call, appended by whichever node made it
    models_used: Annotated[list[dict], operator.add]
    metrics: dict  # every computed number: insights, recommendations, outlook, notes
    brief: dict  # MarketBrief
