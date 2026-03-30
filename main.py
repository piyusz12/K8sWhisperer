"""
main.py — FastAPI entry point for K8sWhisperer.

Endpoints:
  POST /webhook/alertmanager   — receives Alertmanager payloads
  POST /webhook/slack/actions  — receives Slack interactive button callbacks
  GET  /health                 — liveness probe
  GET  /incidents/{thread_ts}  — retrieve incident state from checkpointer
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import uuid
from typing import Any

import structlog
import uvicorn
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from graph import get_graph
from await_approval import set_approval
from config import settings
from alertmanager import parse_alertmanager_payload
from observe import observe_loop, _active_incident_keys

# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.dev.ConsoleRenderer(),
    ]
)

log = structlog.get_logger(__name__)

app = FastAPI(
    title="K8sWhisperer",
    description="Autonomous Kubernetes Incident Response Agent",
    version="1.0.0",
)

_observe_task: asyncio.Task | None = None


@app.on_event("startup")
async def start_observe_loop() -> None:
    """Launch the autonomous 30-second cluster polling loop on startup."""
    global _observe_task

    async def _agent_callback(incident: dict, thread_id: str, dedup_key: str) -> None:
        await _run_agent(incident, thread_id)
        # Remove dedup key once resolved so future recurrences are re-detected
        _active_incident_keys.discard(dedup_key)

    _observe_task = asyncio.create_task(observe_loop(_agent_callback))
    log.info("observe_loop_launched", interval_seconds=30)


@app.on_event("shutdown")
async def stop_observe_loop() -> None:
    global _observe_task
    if _observe_task:
        _observe_task.cancel()
        log.info("observe_loop_stopped")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Health check ───────────────────────────────────────────────────────────────

@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "agent": "K8sWhisperer"}


# ── Alertmanager webhook ───────────────────────────────────────────────────────

@app.post("/webhook/alertmanager")
async def alertmanager_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    """
    Receive Alertmanager webhook, parse all firing alerts, and launch
    an agent run for each one in the background.
    """
    body = await request.json()
    log.info("alertmanager_webhook_received", alert_count=len(body.get("alerts", [])))

    incidents = parse_alertmanager_payload(body)

    if not incidents:
        return {"status": "no_firing_alerts", "processed": 0}

    run_ids = []
    for incident in incidents:
        # Each incident gets a deterministic thread_id for checkpointing
        thread_id = f"incident-{incident['alert_name']}-{uuid.uuid4().hex[:8]}"
        run_ids.append(thread_id)
        background_tasks.add_task(_run_agent, incident, thread_id)
        log.info("incident_dispatched", thread_id=thread_id, alert=incident["alert_name"])

    return {
        "status": "accepted",
        "processed": len(incidents),
        "thread_ids": run_ids,
    }


async def _run_agent(initial_state: dict[str, Any], thread_id: str) -> None:
    """Run the LangGraph agent for a single incident."""
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id}}

    log.info("agent_run_start", thread_id=thread_id)
    try:
        final_state = await graph.ainvoke(initial_state, config=config)
        log.info(
            "agent_run_complete",
            thread_id=thread_id,
            resolved=final_state.get("incident_resolved"),
        )
    except Exception as e:
        log.error("agent_run_failed", thread_id=thread_id, error=str(e), exc_info=True)


# ── Slack interactive actions (approval buttons) ──────────────────────────────

@app.post("/webhook/slack/actions")
async def slack_actions(request: Request) -> Response:
    """
    Handle Slack interactive component payloads (button clicks).
    Slack sends application/x-www-form-urlencoded with a 'payload' field.
    """
    import json as _json
    from urllib.parse import parse_qs

    body_bytes = await request.body()
    form_data = parse_qs(body_bytes.decode())
    payload_str = form_data.get("payload", ["{}"])[0]

    try:
        payload = _json.loads(payload_str)
    except _json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid Slack payload")

    # Extract action details
    actions = payload.get("actions", [])
    message_ts = payload.get("message", {}).get("ts", "")

    for action in actions:
        action_id = action.get("action_id", "")
        if action_id == "approve_remediation":
            set_approval(message_ts, approved=True)
            log.info("slack_approval_granted", ts=message_ts)
        elif action_id == "reject_remediation":
            set_approval(message_ts, approved=False)
            log.info("slack_approval_rejected", ts=message_ts)

    # Acknowledge immediately (Slack requires < 3s response)
    return Response(content="", status_code=200)


# ── Incident state inspector ───────────────────────────────────────────────────

@app.get("/incidents/{thread_id}")
async def get_incident_state(thread_id: str) -> dict[str, Any]:
    """Retrieve the persisted state of an incident from the MemorySaver checkpointer."""
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id}}

    try:
        state = await graph.aget_state(config)
        if state is None:
            raise HTTPException(status_code=404, detail="Incident not found")
        return {
            "thread_id": thread_id,
            "values": state.values,
            "next": list(state.next),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Dev: fire a test alert ─────────────────────────────────────────────────────

@app.post("/dev/test-alert")
async def fire_test_alert(background_tasks: BackgroundTasks) -> dict[str, Any]:
    """
    Convenience endpoint for local testing — fires a synthetic CrashLoopBackOff alert.
    Only available when not in production.
    """
    test_payload = {
        "version": "4",
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "KubePodCrashLooping",
                    "namespace": "default",
                    "pod": "nginx-deployment-abc123",
                    "deployment": "nginx-deployment",
                    "severity": "high",
                    "container": "nginx",
                },
                "annotations": {
                    "summary": "Pod nginx-deployment-abc123 is crash looping",
                    "description": "Pod has been restarting continuously for 15 minutes",
                },
                "startsAt": "2024-01-15T10:00:00Z",
            }
        ],
    }

    incidents = parse_alertmanager_payload(test_payload)
    thread_id = f"test-{uuid.uuid4().hex[:8]}"
    background_tasks.add_task(_run_agent, incidents[0], thread_id)

    return {"status": "test_alert_fired", "thread_id": thread_id}


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )
