"""
observe.py — Stage 01: Autonomous cluster observer (PS1 requirement).

Polls all namespaces every 30 seconds via kubectl MCP tools, normalises
pod/event data into a ClusterState snapshot, and fires the agent pipeline
for any newly detected anomalies.

This runs as a background asyncio task launched at FastAPI startup.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import structlog

from config import settings
from mcp_client import MCPKubectlClient

log = structlog.get_logger(__name__)

OBSERVE_INTERVAL_SECONDS = 30

# Track anomalies we've already dispatched so we don't re-fire
_active_incident_keys: set[str] = set()


# ── Anomaly detection heuristics ─────────────────────────────────────────────

def _detect_anomalies(pods_output: str, events_output: str, namespace: str) -> list[dict]:
    """
    Parse raw kubectl output and return a list of detected anomaly dicts.
    Each dict matches the Alertmanager incident format expected by the agent.
    """
    anomalies: list[dict] = []
    lines = pods_output.splitlines()

    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        pod_name = parts[0]
        ready = parts[1] if len(parts) > 1 else ""
        status = parts[2] if len(parts) > 2 else ""
        restarts_str = parts[3] if len(parts) > 3 else "0"

        try:
            restarts = int(restarts_str)
        except ValueError:
            restarts = 0

        # CrashLoopBackOff
        if "CrashLoopBackOff" in status and restarts > 3:
            anomalies.append(_make_anomaly(
                namespace, pod_name, "KubePodCrashLooping",
                "crash_loop", "high",
                f"Pod {pod_name} in CrashLoopBackOff with {restarts} restarts",
            ))

        # OOMKilled
        elif "OOMKilled" in status:
            anomalies.append(_make_anomaly(
                namespace, pod_name, "KubePodOOMKilled",
                "oom_killed", "high",
                f"Pod {pod_name} killed by OOM",
            ))

        # ImagePullBackOff
        elif "ImagePullBackOff" in status or "ErrImagePull" in status:
            anomalies.append(_make_anomaly(
                namespace, pod_name, "KubePodImagePullBackOff",
                "image_pull_error", "medium",
                f"Pod {pod_name} cannot pull image",
            ))

        # Pending for > 1 cycle (we flag any Pending here; classifier refines)
        elif status == "Pending":
            anomalies.append(_make_anomaly(
                namespace, pod_name, "KubePodPending",
                "pod_pending", "medium",
                f"Pod {pod_name} stuck in Pending",
            ))

        # Evicted
        elif "Evicted" in status:
            anomalies.append(_make_anomaly(
                namespace, pod_name, "KubePodEvicted",
                "evicted_pod", "low",
                f"Pod {pod_name} has been evicted",
            ))

    return anomalies


def _make_anomaly(
    namespace: str, pod: str, alertname: str,
    kind: str, severity: str, description: str,
) -> dict:
    return {
        "alert_name": alertname,
        "alert_labels": {
            "alertname": alertname,
            "namespace": namespace,
            "pod": pod,
            "severity": severity,
        },
        "alert_annotations": {
            "summary": description,
            "description": description,
        },
        "raw_alert": {
            "source": "observe_loop",
            "detected_at": datetime.now(timezone.utc).isoformat(),
        },
        "diagnostic_data": [],
        "tool_results": [],
        "audit_log": [],
        "events": [],
        "anomalies": [],
        "human_approved": False,
        "iteration_count": 0,
        "current_step_index": 0,
        "execution_attempts": 0,
        "incident_resolved": False,
        "confidence_score": 0.8,
    }


async def _scan_namespace(client: MCPKubectlClient, namespace: str) -> list[dict]:
    """Scan a single namespace and return detected anomalies."""
    try:
        pods_output = await client.call_tool("get_pod_status", {"namespace": namespace})
    except Exception as e:
        log.warning("observe_pod_scan_failed", namespace=namespace, error=str(e))
        return []

    try:
        events_output = await client.call_tool("get_events", {"namespace": namespace})
    except Exception as e:
        events_output = ""

    return _detect_anomalies(pods_output, events_output, namespace)


async def observe_once(agent_callback) -> None:
    """
    Single observe cycle: scan all namespaces, detect anomalies,
    dispatch new ones to the agent pipeline via agent_callback.
    """
    log.info("observe_cycle_start")

    try:
        async with MCPKubectlClient() as client:
            # Get all namespaces
            try:
                ns_output = await client.call_tool("list_all_pods", {})
                # Parse namespace list from output or fall back to common namespaces
                namespaces = _parse_namespaces(ns_output)
            except Exception:
                namespaces = ["default", "kube-system"]

            all_anomalies: list[dict] = []
            for ns in namespaces:
                anomalies = await _scan_namespace(client, ns)
                all_anomalies.extend(anomalies)

    except Exception as e:
        log.error("observe_cycle_failed", error=str(e))
        return

    dispatched = 0
    for anomaly in all_anomalies:
        # Deduplicate: same pod+kind shouldn't fire twice while still active
        key = f"{anomaly['alert_labels']['namespace']}/{anomaly['alert_labels']['pod']}/{anomaly['alert_name']}"
        if key not in _active_incident_keys:
            _active_incident_keys.add(key)
            thread_id = f"observe-{uuid.uuid4().hex[:8]}"
            log.info("observe_anomaly_dispatched", key=key, thread_id=thread_id)
            asyncio.create_task(agent_callback(anomaly, thread_id, key))
            dispatched += 1

    log.info("observe_cycle_done", anomalies=len(all_anomalies), dispatched=dispatched)


def _parse_namespaces(pods_output: str) -> list[str]:
    """Extract unique namespace names from kubectl get pods --all-namespaces output."""
    if not pods_output or "No resources found" in pods_output:
        return ["default"]

    namespaces: set[str] = set()
    for line in pods_output.splitlines()[1:]:  # skip header
        parts = line.split()
        if parts:
            namespaces.add(parts[0])
    return list(namespaces) if namespaces else ["default"]


async def observe_loop(agent_callback, clear_key_callback=None) -> None:
    """
    Continuous observe loop — runs forever, polling every OBSERVE_INTERVAL_SECONDS.
    agent_callback(incident_dict, thread_id, dedup_key) is called for each new anomaly.
    """
    log.info("observe_loop_started", interval=OBSERVE_INTERVAL_SECONDS)
    while True:
        await observe_once(agent_callback)
        await asyncio.sleep(OBSERVE_INTERVAL_SECONDS)
