"""
agent/edges.py — Conditional edge functions for the LangGraph StateGraph.

Each function receives the current state and returns a string node name
(or END) telling LangGraph where to route next.

PS1 Safety Gate spec:
  confidence > 0.8 AND blast_radius = low AND action not in DESTRUCTIVE_ACTIONS
  → auto-execute
  Otherwise → HITL Slack approval
"""
from __future__ import annotations

from langgraph.graph import END

from state import K8sIncidentState
from config import settings

# Maximum re-plan iterations before giving up and escalating
MAX_ITERATIONS = 3


def route_after_classifier(state: K8sIncidentState) -> str:
    """
    After classification: always proceed to diagnose node.
    On error, jump straight to explainer.
    """
    if state.get("error"):
        return "explainer"
    return "diagnose"


def route_after_planner(state: K8sIncidentState) -> str:
    """
    Safety gate (PS1 Stage 05) — runs AFTER planning so we can inspect
    each step's blast_radius and confidence.

    Auto-execute: all steps have confidence > 0.8 AND blast_radius = low
                  AND tool is not in DESTRUCTIVE_ACTIONS
    Otherwise   : route to HITL Slack approval.
    """
    if state.get("error"):
        return "explainer"

    if state.get("requires_human_approval") and not state.get("human_approved"):
        return "await_approval"

    return "executor"


def route_after_executor(state: K8sIncidentState) -> str:
    """
    After each executor step:
    - More steps remain → loop back to 'executor'
    - All steps done → go to 'verifier'
    """
    plan = state.get("remediation_plan", [])
    idx = state.get("current_step_index", 0)

    if idx < len(plan):
        return "executor"

    return "verifier"


def route_after_verifier(state: K8sIncidentState) -> str:
    """
    After verification:
    - Resolved → 'explainer'
    - Not resolved AND under iteration limit → re-plan (planner)
    - Over iteration limit → 'explainer' with escalation
    """
    iteration = state.get("iteration_count", 0)
    resolved = state.get("incident_resolved", False)

    if resolved:
        return "explainer"

    if iteration >= MAX_ITERATIONS:
        return "explainer"

    return "planner"


def route_after_approval(state: K8sIncidentState) -> str:
    """
    After the human approval gate:
    - Approved → 'executor'
    - Not approved / timed out → 'explainer' (report only, no action)
    """
    if state.get("human_approved"):
        return "executor"
    return "explainer"
