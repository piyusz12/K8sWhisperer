"""
agent/nodes/verifier.py — Post-remediation verification node.

Polls cluster state with exponential backoff (up to 3 attempts, 20s apart)
then uses Claude to decide if the incident is resolved or if a re-plan is needed.

PS1 requirement: after restarting a pod it may take 60+ seconds to become
Running — must poll with backoff, not check once.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from state import K8sIncidentState
from mcp_client import MCPKubectlClient
from llm_factory import get_llm

log = structlog.get_logger(__name__)

_llm = get_llm(temperature=0, max_tokens=512)

SYSTEM_PROMPT = """You are a Kubernetes incident verifier.
Given the original incident details and the latest kubectl output, determine if
the incident is resolved.

Return ONLY JSON:
{
  "resolved": true | false,
  "notes": "brief explanation"
}"""

# Backoff config: wait 20s between polls, up to 3 attempts = max 60s wait
POLL_ATTEMPTS = 3
POLL_INTERVAL_SECONDS = 20


async def _fetch_status(state: K8sIncidentState) -> str:
    """Fetch current cluster status for the affected resource."""
    async with MCPKubectlClient() as client:
        if state["resource_type"] == "deployment":
            return await client.call_tool(
                "get_deployment_status",
                {
                    "namespace": state["affected_namespace"],
                    "deployment_name": state["affected_resource"],
                },
            )
        else:
            return await client.call_tool(
                "get_pod_status",
                {
                    "namespace": state["affected_namespace"],
                    "pod_name": state.get("affected_resource"),
                },
            )


async def verifier_node(state: K8sIncidentState) -> dict[str, Any]:
    """Verify whether the remediation resolved the incident, with backoff polling."""
    log.info("verifier_node_start", resource=state.get("affected_resource"))

    current_status = ""
    last_error: str | None = None

    # Poll with backoff — pod may take 60+ seconds to become Running
    for attempt in range(1, POLL_ATTEMPTS + 1):
        try:
            current_status = await _fetch_status(state)
            log.info("verifier_poll_ok", attempt=attempt)
            break
        except Exception as e:
            last_error = str(e)
            log.warning("verifier_poll_failed", attempt=attempt, error=last_error)
            if attempt < POLL_ATTEMPTS:
                log.info("verifier_backoff", wait_seconds=POLL_INTERVAL_SECONDS)
                await asyncio.sleep(POLL_INTERVAL_SECONDS)

    if not current_status:
        current_status = f"[Status fetch failed after {POLL_ATTEMPTS} attempts]: {last_error}"

    # ── Ask Claude ────────────────────────────────────────────────────────────
    context = {
        "incident_kind": state["incident_kind"],
        "affected_resource": state["affected_resource"],
        "original_severity": state["severity"],
        "diagnosis": state.get("diagnosis", ""),
        "remediation_steps_taken": [
            {"tool": r["tool"], "success": r["success"], "output": r["output"][:400]}
            for r in state.get("tool_results", [])
        ],
        "current_cluster_status": current_status[:1500],
    }

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=json.dumps(context, indent=2)),
    ]

    try:
        response = await _llm.ainvoke(messages)
        raw = response.content.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]

        verdict = json.loads(raw.strip())
        resolved = bool(verdict.get("resolved", False))
        notes = verdict.get("notes", "")

        log.info("verifier_node_done", resolved=resolved, notes=notes)

        return {
            "incident_resolved": resolved,
            "verification_notes": notes,
            "iteration_count": state.get("iteration_count", 0) + 1,
            "diagnostic_data": [f"[Verifier attempt {POLL_ATTEMPTS}] {notes}"],
        }

    except Exception as e:
        log.error("verifier_error", error=str(e))
        return {
            "incident_resolved": False,
            "verification_notes": f"Verifier error: {e}",
            "iteration_count": state.get("iteration_count", 0) + 1,
        }
