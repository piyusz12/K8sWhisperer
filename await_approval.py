"""
agent/nodes/await_approval.py — Human-in-the-loop approval gate.

Posts an interactive Slack message with ✅ Approve / ❌ Reject buttons,
then polls for the human's response (stored via a FastAPI callback).
Times out after 5 minutes and defaults to no-action (safe).
"""
from __future__ import annotations

import asyncio
from typing import Any

import structlog

from state import K8sIncidentState
from slack import SlackNotifier

log = structlog.get_logger(__name__)

# Shared in-memory store for approval responses
# In production, use Redis or a DB for multi-instance deployments
_approval_store: dict[str, bool | None] = {}

APPROVAL_TIMEOUT_SECONDS = 300  # 5 minutes
POLL_INTERVAL_SECONDS = 5


def set_approval(thread_ts: str, approved: bool) -> None:
    """Called by the FastAPI /approve webhook endpoint."""
    _approval_store[thread_ts] = approved
    log.info("approval_received", thread_ts=thread_ts, approved=approved)


async def await_approval_node(state: K8sIncidentState) -> dict[str, Any]:
    """Post approval request to Slack and wait for human response."""
    log.info("await_approval_node_start", resource=state.get("affected_resource"))

    notifier = SlackNotifier()

    # Post the approval-request message and capture its thread_ts
    ts = await notifier.post_approval_request(
        alert_name=state["alert_name"],
        severity=state["severity"],
        incident_kind=state["incident_kind"],
        resource=state["affected_resource"],
        namespace=state["affected_namespace"],
        reasoning=state.get("classifier_reasoning", ""),
    )

    # Register the pending approval
    _approval_store[ts] = None

    # Poll with timeout
    elapsed = 0
    while elapsed < APPROVAL_TIMEOUT_SECONDS:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        elapsed += POLL_INTERVAL_SECONDS

        decision = _approval_store.get(ts)
        if decision is not None:
            log.info(
                "approval_decision_received",
                approved=decision,
                elapsed_s=elapsed,
            )
            return {
                "human_approved": decision,
                "slack_message_ts": ts,
            }

    # Timed out — safe default is to NOT act
    log.warning("approval_timeout", thread_ts=ts)
    await notifier.post_thread_message(
        thread_ts=ts,
        text="⏱ Approval timed out after 5 minutes. Taking no automated action. Please investigate manually.",
    )

    return {
        "human_approved": False,
        "slack_message_ts": ts,
    }
