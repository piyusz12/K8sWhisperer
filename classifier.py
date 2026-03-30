"""
agent/nodes/classifier.py — Incident classification node.

Receives the raw Alertmanager payload and returns:
  - incident_kind  (one of the IncidentKind literals)
  - severity       (low / medium / high / critical)
  - affected_namespace, affected_resource, resource_type
  - classifier_reasoning
"""
from __future__ import annotations

import json
from typing import Any

import structlog
from langchain_core.messages import HumanMessage, SystemMessage

from state import K8sIncidentState, IncidentKind, Severity
from llm_factory import get_llm

log = structlog.get_logger(__name__)

# ── LLM ───────────────────────────────────────────────────────────────────────

_llm = get_llm(temperature=0, max_tokens=1024)

# ── Prompt ────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are K8sWhisperer's incident classifier.
Your job: analyse an Alertmanager alert payload and return ONLY a JSON object.

Valid incident_kind values:
  crash_loop | oom_killed | image_pull_error | pod_pending |
  node_not_ready | deployment_unavailable | hpa_thrashing |
  pvc_bound_failure | evicted_pod | cpu_throttling | unknown

Valid severity values: low | medium | high | critical

Severity guidelines:
  critical — production down, data loss risk, cascading failure
  high     — significant user impact, degraded service
  medium   — partial impact, single pod, non-critical workload
  low      — informational, resolved quickly, no user impact

Incident kind hints:
  evicted_pod    — pod.status.reason = Evicted
  cpu_throttling — CPU throttled ratio > 0.5 (from Prometheus or events)
  crash_loop     — restartCount > 3, CrashLoopBackOff
  oom_killed     — lastState.terminated.reason = OOMKilled

confidence: float 0.0–1.0 representing certainty of classification.
  1.0 — unmistakable signal (e.g. explicit CrashLoopBackOff label)
  0.7 — strong indication but some ambiguity
  0.4 — weak signal, multiple possibilities

Return ONLY valid JSON (no markdown, no explanation):
{
  "incident_kind": "...",
  "severity": "...",
  "affected_namespace": "...",
  "affected_resource": "...",
  "resource_type": "pod|deployment|node|pvc|hpa",
  "reasoning": "one concise sentence",
  "confidence": 0.0
}"""


def _heuristic_classification(state: K8sIncidentState, reason: str) -> dict[str, Any]:
  labels = state.get("alert_labels", {})
  annotations = state.get("alert_annotations", {})
  alert_name = (labels.get("alertname") or state.get("alert_name") or "").lower()
  summary = (annotations.get("summary") or "").lower()
  description = (annotations.get("description") or "").lower()
  text = " ".join([alert_name, summary, description])

  incident_kind = "unknown"
  severity = labels.get("severity", "medium")

  if "crash" in text or "crashloop" in text:
    incident_kind = "crash_loop"
  elif "oom" in text:
    incident_kind = "oom_killed"
  elif "pending" in text:
    incident_kind = "pod_pending"
  elif "imagepull" in text or "errimagepull" in text:
    incident_kind = "image_pull_error"
  elif "evicted" in text:
    incident_kind = "evicted_pod"

  return {
    "incident_kind": incident_kind,
    "severity": severity,
    "affected_namespace": labels.get("namespace", "default"),
    "affected_resource": labels.get("pod", labels.get("deployment", "unknown")),
    "resource_type": "pod",
    "classifier_reasoning": f"Heuristic classification used: {reason}",
    "confidence_score": 0.55,
  }


# ── Node ───────────────────────────────────────────────────────────────────────

async def classifier_node(state: K8sIncidentState) -> dict[str, Any]:
    """LangGraph node: classifies the incoming Kubernetes incident."""
    log.info("classifier_node_start", alert=state.get("alert_name"))

    alert_text = json.dumps(
        {
            "name": state["alert_name"],
            "labels": state["alert_labels"],
            "annotations": state["alert_annotations"],
        },
        indent=2,
    )

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"Classify this Kubernetes alert:\n\n{alert_text}"),
    ]

    try:
        response = await _llm.ainvoke(messages)
        raw = response.content.strip()

        # Strip potential markdown fences
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()

        classification = json.loads(raw)

        result = {
            "incident_kind": classification.get("incident_kind", "unknown"),
            "severity": classification.get("severity", "medium"),
            "affected_namespace": classification.get(
                "affected_namespace",
                state["alert_labels"].get("namespace", "default"),
            ),
            "affected_resource": classification.get(
                "affected_resource",
                state["alert_labels"].get("pod", state["alert_labels"].get("deployment", "unknown")),
            ),
            "resource_type": classification.get("resource_type", "pod"),
            "classifier_reasoning": classification.get("reasoning", ""),
            "confidence_score": float(classification.get("confidence", 0.7)),
        }

        log.info(
            "classifier_node_done",
            kind=result["incident_kind"],
            severity=result["severity"],
            resource=result["affected_resource"],
        )
        return result

    except json.JSONDecodeError as e:
      log.error("classifier_json_parse_error", error=str(e), raw=raw)
      return _heuristic_classification(state, f"JSON parse error: {e}")
    except Exception as e:
      log.error("classifier_llm_error", error=str(e))
      return _heuristic_classification(state, str(e))
