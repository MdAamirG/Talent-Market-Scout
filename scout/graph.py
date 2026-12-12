"""Wire the nodes into the graph.

START -> intake -> assess_clarity -> (ask_user -> assess_clarity)* -> plan_search
      -> fetch_agent <-> tools -> dedupe_filter -> analyse_batch -> compute_metrics
      -> write_brief -> END
dedupe_filter -> broaden_plan -> fetch_agent while too few postings are relevant (two retries).
Otherwise dedupe_filter fans out with Send: one parallel analyse_batch per 75 postings.
"""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from scout.nodes import analyse, brief, clarify, fetch
from scout.state import ScoutState


def recursion_limit(target: int, max_searches: int | None = None) -> int:
    """Steps the longest possible run can take, so a large target never hits LangGraph's limit.

    Each round allows its searches plus the turns that run nothing, at two steps a turn.
    """
    turns = fetch.search_cap(target, max_searches) * fetch.MAX_IDLE_TURNS + fetch.MAX_IDLE_TURNS
    return 20 + 2 * turns * fetch.MAX_ROUNDS


def build_graph(checkpointer: BaseCheckpointSaver | None = None) -> CompiledStateGraph:
    """A checkpointer is required for interrupt(): it is what lets a paused run resume."""
    graph = StateGraph(ScoutState)
    for node in (
        clarify.intake,
        clarify.assess_clarity,
        clarify.ask_user,
        fetch.plan_search,
        fetch.fetch_agent,
        fetch.tools,
        fetch.dedupe_filter,
        fetch.broaden_plan,
        analyse.analyse_batch,
        brief.compute_metrics,
        brief.write_brief,
    ):
        graph.add_node(node.__name__, node)

    graph.add_edge(START, "intake")
    graph.add_edge("intake", "assess_clarity")
    # The two routing decisions are mapped from labels, which the generated diagram shows.
    graph.add_conditional_edges(
        "assess_clarity",
        clarify.route_after_assess,
        {"clear": "plan_search", "unclear": "ask_user", "no role": END},
    )
    graph.add_edge("ask_user", "assess_clarity")
    graph.add_edge("plan_search", "fetch_agent")
    graph.add_conditional_edges("fetch_agent", fetch.route_after_agent, ["tools", "dedupe_filter"])
    graph.add_conditional_edges("tools", fetch.route_after_tools, ["fetch_agent", "dedupe_filter"])
    graph.add_conditional_edges(
        "dedupe_filter",
        fetch.route_after_filter,  # a list of Send goes straight to analyse_batch
        {
            "too few": "broaden_plan",
            "enough or retries used": "analyse_batch",
            "no postings": "compute_metrics",
        },
    )
    graph.add_edge("broaden_plan", "fetch_agent")
    graph.add_edge("analyse_batch", "compute_metrics")  # runs once, after every batch is done
    graph.add_edge("compute_metrics", "write_brief")
    graph.add_edge("write_brief", END)
    return graph.compile(checkpointer=checkpointer or MemorySaver())
