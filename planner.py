"""
agent/nodes/planner.py — Remediation planning node.

Reads the classification + diagnostic data from state and asks Claude
to produce a structured, ordered list of kubectl actions.

The plan is a list of RemediationStep dicts that the executor node
will iterate through one by one.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from state import K8sIncidentState, RemediationStep
from llm_factory import get_llm
from config import settings

log = structlog.get_logger(__name__)

_llm = get_llm(temperature=0, max_tokens=2048)

# ── Available tools summary for the planner ────────────────────────────────────

TOOL_CATALOGUE = """
Available MCP kubectl tools:
  get_pod_status(namespace, pod_name?, label_selector?)
  get_pod_logs(namespace, pod_name, container?, tail_lines?, previous?)
  describe_pod(namespace, pod_name)
  describe_node(node_name)
  get_events(namespace, field_selector?)
  get_deployment_status(namespace, deployment_name)
  get_top_pods(namespace)
  get_top_nodes()
  restart_deployment(namespace, deployment_name)          [DESTRUCTIVE]
  rollback_deployment(namespace, deployment_name, revision?) [DESTRUCTIVE]
  delete_pod(namespace, pod_name, force?)                 [DESTRUCTIVE]
  scale_deployment(namespace, deployment_name, replicas)  [DESTRUCTIVE]
  patch_resource_limits(namespace, deployment_name, container_name,
                        cpu_request?, cpu_limit?, memory_request?, memory_limit?) [DESTRUCTIVE]
  cordon_node(node_name)                                  [DESTRUCTIVE]
  drain_node(node_name, ignore_daemonsets?)               [DESTRUCTIVE]
"""

SYSTEM_PROMPT = f"""You are K8sWhisperer's remediation planner for a Kubernetes cluster.
Given an incident classification and diagnostic data, produce a precise, ordered
remediation plan as a JSON array of steps.

{TOOL_CATALOGUE}

Rules:
1. Always start with read-only diagnostic steps (get_pod_logs, describe_pod, get_events).
2. Then apply the minimal destructive action needed.
3. End with a verification step (get_pod_status or get_deployment_status).
4. Never delete a StatefulSet pod unless it is CrashLoopBackOff with no other option.
5. For OOMKilled: suggest patch_resource_limits BEFORE deleting the pod.
6. For ImagePullBackOff: do NOT restart — it will fail again; describe the pod to confirm the image tag.
7. For evicted_pod: delete the evicted pod to trigger rescheduling.
8. For cpu_throttling: patch CPU limit upward, then verify throttle drops.
9. Keep the plan ≤ 6 steps.

blast_radius classification:
  low    — read-only ops, or restart of a single non-critical pod
  medium — resource limit patch, scale change, or single pod delete
  high   — deployment rollback, node cordon/drain, or multi-pod impact

confidence: 0.0–1.0 how certain this step will resolve the issue.

Return ONLY a JSON object (no markdown):
{{
  "plan_summary": "one sentence describing the overall approach",
  "steps": [
    {{
      "id": "step_1",
      "description": "human-readable intent",
      "tool": "tool_name",
      "args": {{}},
      "is_destructive": false,
      "blast_radius": "low|medium|high",
      "confidence": 0.9,
      "expected_outcome": "what success looks like"
    }}
  ]
}}"""


async def planner_node(state: K8sIncidentState) -> dict[str, Any]:
    """LangGraph node: produces a structured remediation plan."""
    log.info(
        "planner_node_start",
        kind=state.get("incident_kind"),
        resource=state.get("affected_resource"),
    )

    context = {
        "incident_kind": state["incident_kind"],
        "severity": state["severity"],
        "namespace": state["affected_namespace"],
        "resource": state["affected_resource"],
        "resource_type": state["resource_type"],
        "classifier_reasoning": state["classifier_reasoning"],
        "confidence_score": state.get("confidence_score", 0.7),
        "diagnosis": state.get("diagnosis", ""),
        "diagnostic_data": state.get("diagnostic_data", []),
        "previous_tool_results": [
            {"tool": r["tool"], "success": r["success"], "output_snippet": r["output"][:300]}
            for r in state.get("tool_results", [])
        ],
        "execution_attempts": state.get("execution_attempts", 0),
    }

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(
            content=(
                f"Plan remediation for this incident:\n\n{json.dumps(context, indent=2)}"
            )
        ),
    ]

    try:
        response = await asyncio.wait_for(_llm.ainvoke(messages), timeout=15)
        raw = response.content.strip()

        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()

        plan_data = json.loads(raw)
        steps: list[RemediationStep] = plan_data.get("steps", [])

        # Ensure each step has required fields with sensible defaults
        for i, step in enumerate(steps):
            step.setdefault("id", f"step_{i + 1}")
            step.setdefault("is_destructive", False)
            step.setdefault("expected_outcome", "No errors returned")
            step.setdefault("blast_radius", "medium" if step.get("is_destructive") else "low")
            step.setdefault("confidence", 0.7)

        # Safety gate: require human approval if any step is high blast_radius,
        # confidence < 0.8, or is destructive — matching PS1 spec exactly
        DESTRUCTIVE_TOOLS = {
            "restart_deployment", "rollback_deployment", "delete_pod",
            "scale_deployment", "patch_resource_limits", "cordon_node", "drain_node",
        }
        requires_approval = any(
            step.get("blast_radius") == "high"
            or float(step.get("confidence", 0)) < 0.8
            or step.get("tool") in DESTRUCTIVE_TOOLS
            for step in steps
            if step.get("blast_radius") != "low" or step.get("tool") in DESTRUCTIVE_TOOLS
        )
        # Auto-execute only when: confidence > 0.8 AND blast_radius = low AND not destructive
        auto_executable = all(
            float(step.get("confidence", 0)) > 0.8
            and step.get("blast_radius") == "low"
            and step.get("tool") not in DESTRUCTIVE_TOOLS
            for step in steps
        )
        requires_human_approval = not auto_executable

        # In dry-run mode, keep pipeline moving without waiting on Slack approvals.
        if settings.dry_run:
            requires_human_approval = False

        log.info("planner_node_done", steps=len(steps), requires_approval=requires_human_approval)

        return {
            "remediation_plan": steps,
            "plan_summary": plan_data.get("plan_summary", "Automated remediation plan"),
            "current_step_index": 0,
            "requires_human_approval": requires_human_approval,
        }

    except Exception as e:
        log.error("planner_fallback", error=str(e))
        # Fallback: basic diagnostic-only plan
        fallback_steps: list[RemediationStep] = [
            {
                "id": "step_1",
                "description": "Describe the affected resource for diagnostics",
                "tool": "describe_pod",
                "args": {
                    "namespace": state["affected_namespace"],
                    "pod_name": state["affected_resource"],
                },
                "is_destructive": False,
                "blast_radius": "low",
                "confidence": 1.0,
                "expected_outcome": "Pod description retrieved",
            }
        ]
        return {
            "remediation_plan": fallback_steps,
            "plan_summary": "Fallback: diagnostic-only plan (planner failed)",
            "current_step_index": 0,
            "requires_human_approval": False,
        }
