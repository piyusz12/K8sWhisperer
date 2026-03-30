"""
agent/state.py — Immutable-ish TypedDict that flows through every LangGraph node.

Design principle: nodes READ the state and RETURN a partial dict to merge.
LangGraph's reducer merges returned keys into the running state automatically.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict
import operator


# ── Type aliases ─────────────────────────────────────────────────────────────

Severity = Literal["low", "medium", "high", "critical"]
BlastRadius = Literal["low", "medium", "high"]
IncidentKind = Literal[
    "crash_loop",
    "oom_killed",
    "image_pull_error",
    "pod_pending",
    "node_not_ready",
    "deployment_unavailable",
    "hpa_thrashing",
    "pvc_bound_failure",
    "evicted_pod",
    "cpu_throttling",
    "unknown",
]


class Anomaly(TypedDict):
    type: IncidentKind
    severity: Severity
    affected_resource: str
    affected_namespace: str
    confidence: float          # 0.0 – 1.0


class LogEntry(TypedDict):
    timestamp: str
    incident_kind: str
    severity: str
    affected_resource: str
    affected_namespace: str
    confidence: float
    diagnosis: str
    plan_summary: str
    actions_taken: list[dict]
    resolved: bool
    verification_notes: str
    final_report: str


class RemediationStep(TypedDict):
    id: str                          # e.g. "step_1"
    description: str                 # Human-readable intent
    tool: str                        # MCP tool name
    args: dict[str, Any]             # Tool arguments
    is_destructive: bool             # Warns the verifier
    expected_outcome: str            # Used by verifier to assess success
    blast_radius: BlastRadius        # low / medium / high
    confidence: float                # 0.0 – 1.0 confidence this step will help


class ToolResult(TypedDict):
    step_id: str
    tool: str
    args: dict[str, Any]
    output: str
    success: bool
    error: str | None


# ── Main state ────────────────────────────────────────────────────────────────

class K8sIncidentState(TypedDict):
    # ── Raw inputs ───────────────────────────────────────────────────────────
    raw_alert: dict[str, Any]            # Original Alertmanager payload
    alert_name: str
    alert_labels: dict[str, str]         # namespace, pod, deployment, etc.
    alert_annotations: dict[str, str]    # summary, description

    # ── Observe cycle data ───────────────────────────────────────────────────
    events: list[dict]                   # Raw kubectl events from observe cycle
    anomalies: list[Anomaly]             # Detected anomalies with confidence

    # ── Classifier outputs ───────────────────────────────────────────────────
    incident_kind: IncidentKind
    severity: Severity
    affected_namespace: str
    affected_resource: str               # pod/deployment/node name
    resource_type: str                   # "pod", "deployment", "node", etc.
    classifier_reasoning: str
    confidence_score: float              # 0.0 – 1.0 classifier confidence

    # ── Diagnose outputs ─────────────────────────────────────────────────────
    diagnosis: str                       # LLM root cause string with evidence

    # ── Diagnostic context ────────────────────────────────────────────────────
    # Uses operator.add reducer so multiple nodes can append diagnostics
    diagnostic_data: Annotated[list[str], operator.add]

    # ── Planner outputs ──────────────────────────────────────────────────────
    remediation_plan: list[RemediationStep]
    plan_summary: str
    requires_human_approval: bool

    # ── Execution tracking ───────────────────────────────────────────────────
    current_step_index: int
    tool_results: Annotated[list[ToolResult], operator.add]
    execution_attempts: int

    # ── Verification ─────────────────────────────────────────────────────────
    incident_resolved: bool
    verification_notes: str

    # ── Explainer / Slack ────────────────────────────────────────────────────
    slack_message_ts: str | None         # Thread timestamp for follow-ups
    final_report: str                    # Markdown incident post-mortem

    # ── Audit trail ──────────────────────────────────────────────────────────
    audit_log: Annotated[list[LogEntry], operator.add]  # Persistent incident history

    # ── Control flow ─────────────────────────────────────────────────────────
    error: str | None
    human_approved: bool
    iteration_count: int                 # Guard against infinite loops
