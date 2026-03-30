"""
agent/nodes/executor.py — Executes the remediation plan step-by-step via MCP.

Each invocation executes ONE step from the plan and advances current_step_index.
The graph re-routes back to executor until all steps are done or an error occurs.
Respects dry_run mode from settings.
"""
from __future__ import annotations

from typing import Any

import structlog

from state import K8sIncidentState, ToolResult
from config import settings
from mcp_client import MCPKubectlClient

log = structlog.get_logger(__name__)


async def executor_node(state: K8sIncidentState) -> dict[str, Any]:
    """Execute the current step in the remediation plan."""
    plan = state.get("remediation_plan", [])
    idx = state.get("current_step_index", 0)

    if idx >= len(plan):
        log.info("executor_node_plan_complete", total_steps=len(plan))
        return {}  # Nothing to do; edge logic will route to verifier

    step = plan[idx]
    log.info(
        "executor_node_step",
        step_id=step["id"],
        tool=step["tool"],
        destructive=step["is_destructive"],
        dry_run=settings.dry_run,
    )

    # ── Dry-run guard ─────────────────────────────────────────────────────────
    if settings.dry_run and step["is_destructive"]:
        result: ToolResult = {
            "step_id": step["id"],
            "tool": step["tool"],
            "args": step["args"],
            "output": f"[DRY RUN] Would execute: {step['tool']}({step['args']})",
            "success": True,
            "error": None,
        }
        return {
            "tool_results": [result],
            "current_step_index": idx + 1,
        }

    # ── Execute via MCP ───────────────────────────────────────────────────────
    try:
        async with MCPKubectlClient() as client:
            output = await client.call_tool(step["tool"], step["args"])

        result = {
            "step_id": step["id"],
            "tool": step["tool"],
            "args": step["args"],
            "output": output,
            "success": True,
            "error": None,
        }
        log.info("executor_step_success", step_id=step["id"], output_len=len(output))

    except Exception as e:
        error_msg = str(e)
        log.error("executor_step_failed", step_id=step["id"], error=error_msg)
        result = {
            "step_id": step["id"],
            "tool": step["tool"],
            "args": step["args"],
            "output": "",
            "success": False,
            "error": error_msg,
        }

    return {
        "tool_results": [result],      # Appended via operator.add reducer
        "current_step_index": idx + 1,
        "execution_attempts": state.get("execution_attempts", 0) + (
            1 if step["is_destructive"] else 0
        ),
    }
