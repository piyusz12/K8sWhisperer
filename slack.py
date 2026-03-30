"""
integrations/slack.py — Slack Block Kit notifier for K8sWhisperer.

Provides three message templates:
  1. Incident alert  — initial triage notification
  2. Approval gate   — interactive approve/reject buttons
  3. Resolution report — threaded post-mortem after agent completes
"""
from __future__ import annotations

from typing import Any

import structlog
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.errors import SlackApiError

from config import settings

log = structlog.get_logger(__name__)

SEVERITY_EMOJI = {
    "low": "🟡",
    "medium": "🟠",
    "high": "🔴",
    "critical": "🚨",
}

KIND_EMOJI = {
    "crash_loop": "🔄",
    "oom_killed": "💥",
    "image_pull_error": "🖼",
    "pod_pending": "⏳",
    "node_not_ready": "🖥",
    "deployment_unavailable": "🚫",
    "hpa_thrashing": "📈",
    "pvc_bound_failure": "💾",
    "unknown": "❓",
}


class SlackNotifier:
    def __init__(self) -> None:
        self._client = AsyncWebClient(token=settings.slack_bot_token)

    # ── 1. Initial incident alert ─────────────────────────────────────────────

    async def post_incident_alert(
        self,
        alert_name: str,
        severity: str,
        incident_kind: str,
        resource: str,
        namespace: str,
        reasoning: str,
    ) -> str:
        """Post an incident alert. Returns the message timestamp (thread parent)."""
        sev_emoji = SEVERITY_EMOJI.get(severity, "⚠️")
        kind_emoji = KIND_EMOJI.get(incident_kind, "❓")

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"{sev_emoji} K8s Incident: {alert_name}",
                },
            },
            {"type": "divider"},
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Severity*\n{sev_emoji} `{severity.upper()}`"},
                    {"type": "mrkdwn", "text": f"*Kind*\n{kind_emoji} `{incident_kind}`"},
                    {"type": "mrkdwn", "text": f"*Resource*\n`{resource}`"},
                    {"type": "mrkdwn", "text": f"*Namespace*\n`{namespace}`"},
                ],
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Analysis*\n{reasoning}"},
            },
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": "🤖 K8sWhisperer is investigating..."}
                ],
            },
        ]

        return await self._post(blocks=blocks)

    # ── 2. Approval request ────────────────────────────────────────────────────

    async def post_approval_request(
        self,
        alert_name: str,
        severity: str,
        incident_kind: str,
        resource: str,
        namespace: str,
        reasoning: str,
    ) -> str:
        """Post an approval request with interactive buttons. Returns thread_ts."""
        sev_emoji = SEVERITY_EMOJI.get(severity, "⚠️")

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"⚠️ Human Approval Required",
                },
            },
            {"type": "divider"},
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"K8sWhisperer wants to remediate a *{severity.upper()}* incident "
                        f"on `{resource}` in namespace `{namespace}`.\n\n"
                        f"*Incident type:* {incident_kind}\n"
                        f"*Reasoning:* {reasoning}"
                    ),
                },
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "✅ Approve"},
                        "style": "primary",
                        "action_id": "approve_remediation",
                        "value": "approve",
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "❌ Reject"},
                        "style": "danger",
                        "action_id": "reject_remediation",
                        "value": "reject",
                    },
                ],
            },
        ]

        return await self._post(blocks=blocks)

    # ── 3. Resolution report (threaded) ───────────────────────────────────────

    async def post_resolution_report(
        self,
        thread_ts: str,
        narrative: str,
        resolved: bool,
        steps_taken: list[dict],
        dry_run: bool = False,
    ) -> None:
        """Post the final incident report as a thread reply."""
        outcome_emoji = "✅" if resolved else "🔴"
        outcome_text = "Resolved" if resolved else "Escalated — Manual Action Required"
        dry_run_banner = "\n> ⚠️ *DRY RUN MODE* — No changes were made to the cluster." if dry_run else ""

        steps_text = "\n".join(
            f"{'✅' if s['success'] else '❌'} `{s['tool']}` — {s['output'][:120]}{'...' if len(s['output']) > 120 else ''}"
            for s in steps_taken
        ) or "_No steps executed_"

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"{outcome_emoji} Incident {outcome_text}",
                },
            },
            {"type": "divider"},
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": narrative + dry_run_banner},
            },
            {"type": "divider"},
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Steps Executed:*\n{steps_text}",
                },
            },
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": "🤖 K8sWhisperer Autonomous Incident Response"}
                ],
            },
        ]

        await self._post(blocks=blocks, thread_ts=thread_ts)

    # ── Generic thread message ────────────────────────────────────────────────

    async def post_thread_message(self, thread_ts: str, text: str) -> None:
        try:
            await self._client.chat_postMessage(
                channel=settings.slack_channel_id,
                thread_ts=thread_ts,
                text=text,
            )
        except SlackApiError as e:
            log.error("slack_thread_post_error", error=str(e))

    # ── Internal helper ───────────────────────────────────────────────────────

    async def _post(self, blocks: list[dict], thread_ts: str | None = None) -> str:
        """Post a Block Kit message; return the message timestamp."""
        kwargs: dict[str, Any] = {
            "channel": settings.slack_channel_id,
            "blocks": blocks,
            "text": "K8sWhisperer incident notification",  # Fallback text
        }
        if thread_ts:
            kwargs["thread_ts"] = thread_ts

        try:
            response = await self._client.chat_postMessage(**kwargs)
            ts = response["ts"]
            log.info("slack_message_posted", ts=ts)
            return ts
        except SlackApiError as e:
            log.error("slack_post_error", error=str(e))
            return "0"
