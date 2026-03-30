"""
agent/graph.py — K8sWhisperer LangGraph StateGraph.

Node topology (PS1 7-stage pipeline):

  START → classifier → diagnose → planner → [safety gate] → await_approval? → executor ─┐
                                                                    ▲        │             │
                                                                    │        ▼             │
                                                                 planner ← verifier ◄──────┘
                                                                    │
                                                              (resolved or max_iter)
                                                                    │
                                                                explainer → END

Safety gate (after planner, not after classifier):
  confidence > 0.8 AND blast_radius = low AND not DESTRUCTIVE → auto-execute
  Otherwise → HITL Slack approval

MemorySaver checkpointer: every node transition is persisted,
enabling resume-on-crash and per-incident conversation threads.
"""
from __future__ import annotations

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from state import K8sIncidentState
from classifier import classifier_node
from diagnose import diagnose_node
from planner import planner_node
from executor import executor_node
from verifier import verifier_node
from explainer import explainer_node
from await_approval import await_approval_node
from edges import (
    route_after_classifier,
    route_after_planner,
    route_after_executor,
    route_after_verifier,
    route_after_approval,
)


def build_graph() -> StateGraph:
    """Construct and compile the K8sWhisperer incident-response graph."""

    builder = StateGraph(K8sIncidentState)

    # ── Register nodes ────────────────────────────────────────────────────────
    builder.add_node("classifier", classifier_node)
    builder.add_node("diagnose", diagnose_node)
    builder.add_node("await_approval", await_approval_node)
    builder.add_node("planner", planner_node)
    builder.add_node("executor", executor_node)
    builder.add_node("verifier", verifier_node)
    builder.add_node("explainer", explainer_node)

    # ── Entry point ───────────────────────────────────────────────────────────
    builder.set_entry_point("classifier")

    # ── Edges ─────────────────────────────────────────────────────────────────

    # classifier → diagnose (always) or explainer (on error)
    builder.add_conditional_edges(
        "classifier",
        route_after_classifier,
        {
            "diagnose": "diagnose",
            "explainer": "explainer",
        },
    )

    # diagnose → planner (always — diagnose never fails fatally)
    builder.add_edge("diagnose", "planner")

    # planner → safety gate → await_approval or executor
    builder.add_conditional_edges(
        "planner",
        route_after_planner,
        {
            "await_approval": "await_approval",
            "executor": "executor",
            "explainer": "explainer",
        },
    )

    # approval decision
    builder.add_conditional_edges(
        "await_approval",
        route_after_approval,
        {
            "executor": "executor",
            "explainer": "explainer",
        },
    )

    # executor loop: one step at a time
    builder.add_conditional_edges(
        "executor",
        route_after_executor,
        {
            "executor": "executor",
            "verifier": "verifier",
        },
    )

    # verifier: resolved → explainer, else re-plan or escalate
    builder.add_conditional_edges(
        "verifier",
        route_after_verifier,
        {
            "planner": "planner",
            "explainer": "explainer",
        },
    )

    # ── Terminal edge ─────────────────────────────────────────────────────────
    builder.add_edge("explainer", END)

    # ── Compile with MemorySaver checkpointer ─────────────────────────────────
    checkpointer = MemorySaver()
    graph = builder.compile(checkpointer=checkpointer)

    return graph


# Singleton — shared across all FastAPI requests
_graph = build_graph()


def get_graph():
    return _graph
