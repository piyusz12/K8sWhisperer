"""
integrations/alertmanager.py — Parse Alertmanager v2 webhook payloads.

Alertmanager fires a POST to our FastAPI endpoint with a JSON body
matching the Alertmanager webhook schema.  We normalise it into the
fields K8sIncidentState expects.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


# ── Pydantic models for the Alertmanager payload ──────────────────────────────

class AlertAnnotations(BaseModel):
    summary: str = ""
    description: str = ""
    runbook_url: str = ""


class Alert(BaseModel):
    status: str                  # "firing" | "resolved"
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}
    startsAt: str = ""
    endsAt: str = ""
    generatorURL: str = ""
    fingerprint: str = ""


class AlertmanagerPayload(BaseModel):
    version: str = "4"
    groupKey: str = ""
    truncatedAlerts: int = 0
    status: str = "firing"
    receiver: str = ""
    groupLabels: dict[str, str] = {}
    commonLabels: dict[str, str] = {}
    commonAnnotations: dict[str, str] = {}
    externalURL: str = ""
    alerts: list[Alert] = []


def parse_alertmanager_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Convert an Alertmanager webhook payload into a list of incident dicts,
    one per firing alert.  Each dict maps directly to K8sIncidentState input fields.
    """
    try:
        am = AlertmanagerPayload(**payload)
    except Exception:
        # Fallback: treat the raw dict as a single alert
        return [_raw_to_incident(payload)]

    incidents = []
    for alert in am.alerts:
        if alert.status != "firing":
            continue  # Skip resolved alerts

        labels = {**am.commonLabels, **alert.labels}
        annotations = {**am.commonAnnotations, **alert.annotations}

        incident = {
            "raw_alert": payload,
            "alert_name": labels.get("alertname", "UnknownAlert"),
            "alert_labels": labels,
            "alert_annotations": annotations,
            # These fields will be populated by the classifier node:
            "incident_kind": "unknown",
            "severity": labels.get("severity", "medium"),
            "affected_namespace": labels.get("namespace", "default"),
            "affected_resource": (
                labels.get("pod")
                or labels.get("deployment")
                or labels.get("statefulset")
                or labels.get("node")
                or "unknown"
            ),
            "resource_type": _infer_resource_type(labels),
            "classifier_reasoning": "",
            "confidence_score": 0.7,
            "diagnosis": "",
            "diagnostic_data": [],
            "events": [],
            "anomalies": [],
            "remediation_plan": [],
            "plan_summary": "",
            "requires_human_approval": False,
            "current_step_index": 0,
            "tool_results": [],
            "execution_attempts": 0,
            "incident_resolved": False,
            "verification_notes": "",
            "slack_message_ts": None,
            "final_report": "",
            "audit_log": [],
            "error": None,
            "human_approved": False,
            "iteration_count": 0,
        }
        incidents.append(incident)

    return incidents


def _infer_resource_type(labels: dict[str, str]) -> str:
    if labels.get("pod"):
        return "pod"
    if labels.get("deployment"):
        return "deployment"
    if labels.get("statefulset"):
        return "statefulset"
    if labels.get("node"):
        return "node"
    if labels.get("persistentvolumeclaim"):
        return "pvc"
    return "pod"


def _raw_to_incident(raw: dict[str, Any]) -> dict[str, Any]:
    """Minimal parsing fallback for non-standard payloads."""
    return {
        "raw_alert": raw,
        "alert_name": raw.get("alertname", raw.get("name", "UnknownAlert")),
        "alert_labels": raw.get("labels", {}),
        "alert_annotations": raw.get("annotations", {}),
        "incident_kind": "unknown",
        "severity": raw.get("labels", {}).get("severity", "medium"),
        "affected_namespace": raw.get("labels", {}).get("namespace", "default"),
        "affected_resource": raw.get("labels", {}).get("pod", "unknown"),
        "resource_type": "pod",
        "classifier_reasoning": "",
        "confidence_score": 0.7,
        "diagnosis": "",
        "diagnostic_data": [],
        "events": [],
        "anomalies": [],
        "remediation_plan": [],
        "plan_summary": "",
        "requires_human_approval": False,
        "current_step_index": 0,
        "tool_results": [],
        "execution_attempts": 0,
        "incident_resolved": False,
        "verification_notes": "",
        "slack_message_ts": None,
        "final_report": "",
        "audit_log": [],
        "error": None,
        "human_approved": False,
        "iteration_count": 0,
    }
