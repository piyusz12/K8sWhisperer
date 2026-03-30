"""
agent/nodes/explainer.py — Generates the Slack incident narrative and posts it.

Uses Claude to write a clear, structured post-mortem / status update,
then formats it as Slack Block Kit and posts via the Slack SDK.
Also appends a LogEntry to the persistent audit_log JSON file.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from state import K8sIncidentState
from slack import SlackNotifier
from llm_factory import get_llm
from config import settings

AUDIT_LOG_PATH = os.environ.get("AUDIT_LOG_PATH", "audit_log.json")

log = structlog.get_logger(__name__)

_llm = get_llm(temperature=0.3, max_tokens=1024)  # 0.3 for readable prose

SYSTEM_PROMPT = """You are K8sWhisperer, an autonomous Kubernetes incident response agent.
Write a concise Slack incident report. Use plain text (no markdown headers).
Structure:
1. 🚨 *What happened* — one sentence
2. 🔍 *Root cause* — what the diagnostics revealed
3. 🛠 *What I did* — bulleted list of actions taken
4. ✅ *Outcome* — resolved or escalated, and why
5. 📌 *Recommendation* — one actionable tip to prevent recurrence

Keep it under 300 words. Be direct, no fluff."""


async def explainer_node(state: K8sIncidentState) -> dict[str, Any]:
    """Generate incident narrative and post to Slack."""
    log.info("explainer_node_start")

    # ── Build context for Claude ──────────────────────────────────────────────
    actions_taken = "\n".join(
        f"- [{r['tool']}] {'✅' if r['success'] else '❌'} {r['output'][:200]}"
        for r in state.get("tool_results", [])
    )

    prompt = f"""Incident: {state.get('incident_kind')} on {state.get('affected_resource')}
Namespace: {state.get('affected_namespace')}
Severity: {state.get('severity')}
Classification reasoning: {state.get('classifier_reasoning')}
Plan summary: {state.get('plan_summary')}
Actions taken:
{actions_taken or 'None'}
Resolved: {state.get('incident_resolved', False)}
Verification notes: {state.get('verification_notes', '')}"""

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=prompt),
    ]

    try:
        response = await _llm.ainvoke(messages)
        narrative = response.content.strip()
    except Exception as e:
        log.error("explainer_llm_error", error=str(e))
        narrative = f"Incident response completed. Resolution: {state.get('incident_resolved')}. Error generating narrative: {e}"

    # ── Post to Slack ─────────────────────────────────────────────────────────
    notifier = SlackNotifier()
    resolved = state.get("incident_resolved", False)

    # Initial alert (if not already posted)
    existing_ts = state.get("slack_message_ts")
    if not existing_ts:
        ts = await notifier.post_incident_alert(
            alert_name=state["alert_name"],
            severity=state["severity"],
            incident_kind=state["incident_kind"],
            resource=state["affected_resource"],
            namespace=state["affected_namespace"],
            reasoning=state.get("classifier_reasoning", ""),
        )
    else:
        ts = existing_ts

    # Final report as thread reply
    await notifier.post_resolution_report(
        thread_ts=ts,
        narrative=narrative,
        resolved=resolved,
        steps_taken=state.get("tool_results", []),
        dry_run=settings.dry_run,
    )

    # ── Persist to audit log JSON ─────────────────────────────────────────────
    log_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "incident_kind": state.get("incident_kind", "unknown"),
        "severity": state.get("severity", "unknown"),
        "affected_resource": state.get("affected_resource", ""),
        "affected_namespace": state.get("affected_namespace", ""),
        "confidence": state.get("confidence_score", 0.0),
        "diagnosis": state.get("diagnosis", ""),
        "plan_summary": state.get("plan_summary", ""),
        "actions_taken": [
            {
                "tool": r["tool"],
                "success": r["success"],
                "output": r["output"][:200],
            }
            for r in state.get("tool_results", [])
        ],
        "resolved": resolved,
        "verification_notes": state.get("verification_notes", ""),
        "final_report": narrative,
    }
    _append_audit_log(log_entry)

    log.info("explainer_node_done", resolved=resolved)

    return {
        "final_report": narrative,
        "slack_message_ts": ts,
        "audit_log": [log_entry],
    }


def _append_audit_log(entry: dict) -> None:
    """Append one LogEntry dict to the persistent JSON audit log file."""
    try:
        if os.path.exists(AUDIT_LOG_PATH):
            with open(AUDIT_LOG_PATH, "r", encoding="utf-8") as f:
                log_data: list = json.load(f)
        else:
            log_data = []
        log_data.append(entry)
        with open(AUDIT_LOG_PATH, "w", encoding="utf-8") as f:
            json.dump(log_data, f, indent=2, ensure_ascii=False)
        structlog.get_logger(__name__).info(
            "audit_log_written", path=AUDIT_LOG_PATH, total_entries=len(log_data)
        )
    except Exception as e:
        structlog.get_logger(__name__).error("audit_log_write_failed", error=str(e))
