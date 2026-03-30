"""
agent/nodes/diagnose.py — Root cause analysis node (Stage 03).

Specialist sub-agent that fetches kubectl logs, describe, and events for the
affected resource, then uses Claude to synthesise a root cause string with
supporting evidence.  Runs AFTER classifier, BEFORE planner.
"""
from __future__ import annotations

import asyncio
from typing import Any

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from state import K8sIncidentState
from mcp_client import MCPKubectlClient
from llm_factory import get_llm

log = structlog.get_logger(__name__)

_llm = get_llm(temperature=0, max_tokens=1024)

SYSTEM_PROMPT = """You are a Kubernetes SRE performing root cause analysis.
You have been given raw kubectl output (logs, describe, events) for an affected resource.

Synthesise a concise root cause string that:
1. States the immediate cause (e.g. OOM, bad image tag, missing ConfigMap)
2. Cites specific evidence from the kubectl output (quote key lines)
3. Distinguishes planned restarts (rolling update) from unplanned crashes
4. Is understandable to a non-expert engineer

Return ONLY a plain-English paragraph — no JSON, no markdown headers.
Max 150 words."""


async def _fetch(client: MCPKubectlClient, tool: str, args: dict, timeout: int = 10) -> str:
    """Call an MCP tool, return output or an error string."""
    try:
        return await asyncio.wait_for(client.call_tool(tool, args), timeout=timeout)
    except Exception as e:
        return f"[{tool} unavailable: {e}]"


async def diagnose_node(state: K8sIncidentState) -> dict[str, Any]:
    """Gather kubectl evidence and synthesise root cause."""
    ns = state.get("affected_namespace", "default")
    resource = state.get("affected_resource", "")
    rtype = state.get("resource_type", "pod")
    kind = state.get("incident_kind", "unknown")

    log.info("diagnose_node_start", resource=resource, kind=kind)

    raw_evidence: list[str] = []

    async with MCPKubectlClient() as client:
        # Always fetch events — most useful signal
        events = await _fetch(client, "get_events", {
            "namespace": ns,
            "field_selector": f"involvedObject.name={resource}" if resource else None,
        }, timeout=8)
        raw_evidence.append(f"=== Events ===\n{events[:1500]}")

        if rtype == "pod":
            # Describe pod — shows conditions, resource limits, restart reason
            desc = await _fetch(
                client,
                "describe_pod",
                {"namespace": ns, "pod_name": resource},
                timeout=8,
            )
            raw_evidence.append(f"=== Describe Pod ===\n{desc[:2000]}")

            # Current logs
            logs_current = await _fetch(client, "get_pod_logs", {
                "namespace": ns, "pod_name": resource, "tail_lines": 80,
            }, timeout=6)
            raw_evidence.append(f"=== Current Logs (tail 80) ===\n{logs_current[:1500]}")

            # Previous container logs (crash evidence)
            if kind in ("crash_loop", "oom_killed"):
                logs_prev = await _fetch(client, "get_pod_logs", {
                    "namespace": ns, "pod_name": resource,
                    "tail_lines": 50, "previous": True,
                }, timeout=6)
                raw_evidence.append(f"=== Previous Container Logs ===\n{logs_prev[:1000]}")

        elif rtype == "deployment":
            dep_status = await _fetch(client, "get_deployment_status", {
                "namespace": ns, "deployment_name": resource,
            }, timeout=8)
            raw_evidence.append(f"=== Deployment Status ===\n{dep_status[:1500]}")

        elif rtype == "node":
            node_desc = await _fetch(client, "describe_node", {"node_name": resource}, timeout=8)
            raw_evidence.append(f"=== Describe Node ===\n{node_desc[:2000]}")

    evidence_text = "\n\n".join(raw_evidence)

    # Truncate to avoid hitting LLM context limits
    if len(evidence_text) > 6000:
        evidence_text = evidence_text[:6000] + "\n[... truncated ...]"

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=(
            f"Incident: {kind} on {resource} (namespace: {ns})\n\n"
            f"kubectl evidence:\n{evidence_text}"
        )),
    ]

    fallback_diagnosis = (
        f"Heuristic diagnosis: incident kind '{kind}' was detected for '{resource}' in namespace '{ns}'. "
        "Automated kubectl evidence was collected, but LLM synthesis is unavailable. "
        "Use pod events/describe/logs output in diagnostic_data for final root-cause confirmation."
    )

    try:
        # Prevent pipeline stalls when provider quotas are exhausted or model calls hang.
        response = await asyncio.wait_for(_llm.ainvoke(messages), timeout=15)
        diagnosis = response.content.strip()
    except Exception as e:
        log.error("diagnose_llm_error", error=str(e))
        diagnosis = fallback_diagnosis

    log.info("diagnose_node_done", diagnosis_len=len(diagnosis))

    return {
        "diagnosis": diagnosis,
        "diagnostic_data": [f"[Diagnose] {diagnosis}"],
    }
