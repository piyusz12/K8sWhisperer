"""
tools/kubectl_mcp_server.py — Stdio MCP server exposing kubectl operations.

This process is spawned by MCPKubectlClient and communicates over stdin/stdout
using the MCP protocol.  Each tool maps to a safe, scoped kubectl command.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import shlex
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

app = Server("kubectl-tools")

# ── Helper ────────────────────────────────────────────────────────────────────

def _run(cmd: str, timeout: int = 30) -> str:
    """Run a kubectl command and return stdout+stderr."""
    try:
        result = subprocess.run(
            shlex.split(cmd),
            capture_output=True, text=True, timeout=timeout
        )
        output = result.stdout.strip()
        if result.returncode != 0:
            output += f"\n[STDERR]: {result.stderr.strip()}"
        return output or "(no output)"
    except subprocess.TimeoutExpired:
        return f"[TIMEOUT] Command exceeded {timeout}s: {cmd}"
    except Exception as e:
        return f"[ERROR] {e}"


# ── Tool registry ──────────────────────────────────────────────────────────────

@app.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="get_pod_status",
            description="Get detailed status of pods in a namespace, optionally filtered by name or label.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "pod_name": {"type": "string", "description": "Exact pod name (optional)"},
                    "label_selector": {"type": "string", "description": "e.g. app=nginx (optional)"},
                },
                "required": ["namespace"],
            },
        ),
        Tool(
            name="get_pod_logs",
            description="Fetch recent logs from a pod container.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "pod_name": {"type": "string"},
                    "container": {"type": "string", "description": "Container name (optional)"},
                    "tail_lines": {"type": "integer", "default": 50},
                    "previous": {"type": "boolean", "default": False, "description": "Fetch logs from previous (crashed) container"},
                },
                "required": ["namespace", "pod_name"],
            },
        ),
        Tool(
            name="describe_pod",
            description="kubectl describe pod — events, conditions, resource limits, mounts.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "pod_name": {"type": "string"},
                },
                "required": ["namespace", "pod_name"],
            },
        ),
        Tool(
            name="describe_node",
            description="kubectl describe node — conditions, allocated resources, taints.",
            inputSchema={
                "type": "object",
                "properties": {"node_name": {"type": "string"}},
                "required": ["node_name"],
            },
        ),
        Tool(
            name="get_events",
            description="Get Kubernetes events for a namespace, sorted by time.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "field_selector": {"type": "string", "description": "e.g. involvedObject.name=my-pod"},
                },
                "required": ["namespace"],
            },
        ),
        Tool(
            name="get_deployment_status",
            description="Get rollout status and replica counts for a deployment.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "deployment_name": {"type": "string"},
                },
                "required": ["namespace", "deployment_name"],
            },
        ),
        Tool(
            name="restart_deployment",
            description="Perform a rolling restart of a deployment (kubectl rollout restart).",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "deployment_name": {"type": "string"},
                },
                "required": ["namespace", "deployment_name"],
            },
        ),
        Tool(
            name="rollback_deployment",
            description="Roll back a deployment to its previous revision.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "deployment_name": {"type": "string"},
                    "revision": {"type": "integer", "description": "Specific revision number (0 = previous)"},
                },
                "required": ["namespace", "deployment_name"],
            },
        ),
        Tool(
            name="delete_pod",
            description="Force-delete a pod to trigger rescheduling.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "pod_name": {"type": "string"},
                    "force": {"type": "boolean", "default": False},
                },
                "required": ["namespace", "pod_name"],
            },
        ),
        Tool(
            name="scale_deployment",
            description="Scale a deployment to a specified replica count.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "deployment_name": {"type": "string"},
                    "replicas": {"type": "integer"},
                },
                "required": ["namespace", "deployment_name", "replicas"],
            },
        ),
        Tool(
            name="patch_resource_limits",
            description="Patch CPU/memory requests and limits on a deployment.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "deployment_name": {"type": "string"},
                    "container_name": {"type": "string"},
                    "cpu_request": {"type": "string"},
                    "cpu_limit": {"type": "string"},
                    "memory_request": {"type": "string"},
                    "memory_limit": {"type": "string"},
                },
                "required": ["namespace", "deployment_name", "container_name"],
            },
        ),
        Tool(
            name="get_top_pods",
            description="Get CPU/memory consumption for pods (kubectl top pods).",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                },
                "required": ["namespace"],
            },
        ),
        Tool(
            name="get_top_nodes",
            description="Get CPU/memory consumption for all nodes.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="cordon_node",
            description="Cordon a node to prevent new pod scheduling.",
            inputSchema={
                "type": "object",
                "properties": {"node_name": {"type": "string"}},
                "required": ["node_name"],
            },
        ),
        Tool(
            name="drain_node",
            description="Drain a node safely, evicting all pods.",
            inputSchema={
                "type": "object",
                "properties": {
                    "node_name": {"type": "string"},
                    "ignore_daemonsets": {"type": "boolean", "default": True},
                },
                "required": ["node_name"],
            },
        ),
        Tool(
            name="list_all_pods",
            description="List pods across all namespaces for observe-loop anomaly detection.",
            inputSchema={
                "type": "object",
                "properties": {
                    "namespace": {"type": "string", "description": "Use '--all-namespaces' to scan all (default)"},
                },
            },
        ),
        Tool(
            name="delete_evicted_pods",
            description="Delete all pods in Evicted state in a namespace to free resources.",
            inputSchema={
                "type": "object",
                "properties": {"namespace": {"type": "string"}},
                "required": ["namespace"],
            },
        ),
    ]


# ── Tool implementations ───────────────────────────────────────────────────────

@app.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    output = _dispatch(name, arguments)
    return [TextContent(type="text", text=output)]


def _dispatch(name: str, args: dict[str, Any]) -> str:
    ns = args.get("namespace", "default")

    if name == "get_pod_status":
        cmd = f"kubectl get pods -n {ns} -o wide"
        if args.get("pod_name"):
            cmd = f"kubectl get pod {args['pod_name']} -n {ns} -o wide"
        elif args.get("label_selector"):
            cmd += f" -l {args['label_selector']}"
        return _run(cmd)

    elif name == "get_pod_logs":
        flags = f"-n {ns} {args['pod_name']}"
        if args.get("container"):
            flags += f" -c {args['container']}"
        tail = args.get("tail_lines", 50)
        flags += f" --tail={tail}"
        if args.get("previous"):
            flags += " --previous"
        return _run(f"kubectl logs {flags}")

    elif name == "describe_pod":
        return _run(f"kubectl describe pod {args['pod_name']} -n {ns}")

    elif name == "describe_node":
        return _run(f"kubectl describe node {args['node_name']}")

    elif name == "get_events":
        cmd = f"kubectl get events -n {ns} --sort-by='.lastTimestamp'"
        if args.get("field_selector"):
            cmd += f" --field-selector={args['field_selector']}"
        return _run(cmd)

    elif name == "get_deployment_status":
        return _run(
            f"kubectl rollout status deployment/{args['deployment_name']} -n {ns} --timeout=5s"
        ) + "\n" + _run(
            f"kubectl get deployment {args['deployment_name']} -n {ns} -o wide"
        )

    elif name == "restart_deployment":
        return _run(f"kubectl rollout restart deployment/{args['deployment_name']} -n {ns}")

    elif name == "rollback_deployment":
        revision = args.get("revision", 0)
        to_flag = f" --to-revision={revision}" if revision else ""
        return _run(f"kubectl rollout undo deployment/{args['deployment_name']} -n {ns}{to_flag}")

    elif name == "delete_pod":
        force_flag = " --force --grace-period=0" if args.get("force") else ""
        return _run(f"kubectl delete pod {args['pod_name']} -n {ns}{force_flag}")

    elif name == "scale_deployment":
        return _run(
            f"kubectl scale deployment/{args['deployment_name']} "
            f"--replicas={args['replicas']} -n {ns}"
        )

    elif name == "patch_resource_limits":
        patch: dict = {"spec": {"template": {"spec": {"containers": [
            {"name": args["container_name"], "resources": {"requests": {}, "limits": {}}}
        ]}}}}
        container = patch["spec"]["template"]["spec"]["containers"][0]
        if args.get("cpu_request"): container["resources"]["requests"]["cpu"] = args["cpu_request"]
        if args.get("memory_request"): container["resources"]["requests"]["memory"] = args["memory_request"]
        if args.get("cpu_limit"): container["resources"]["limits"]["cpu"] = args["cpu_limit"]
        if args.get("memory_limit"): container["resources"]["limits"]["memory"] = args["memory_limit"]
        patch_json = json.dumps(patch)
        return _run(
            f"kubectl patch deployment {args['deployment_name']} -n {ns} "
            f"--patch '{patch_json}'"
        )

    elif name == "get_top_pods":
        return _run(f"kubectl top pods -n {ns}")

    elif name == "get_top_nodes":
        return _run("kubectl top nodes")

    elif name == "cordon_node":
        return _run(f"kubectl cordon {args['node_name']}")

    elif name == "drain_node":
        flags = "--delete-emptydir-data"
        if args.get("ignore_daemonsets", True):
            flags += " --ignore-daemonsets"
        return _run(f"kubectl drain {args['node_name']} {flags}")

    elif name == "list_all_pods":
        ns_flag = args.get("namespace", "--all-namespaces")
        if ns_flag == "--all-namespaces":
            return _run("kubectl get pods --all-namespaces -o wide")
        return _run(f"kubectl get pods -n {ns_flag} -o wide")

    elif name == "delete_evicted_pods":
        # Delete all Evicted pods in the namespace
        list_output = _run(
            f"kubectl get pods -n {ns} --field-selector=status.reason=Evicted "
            f"-o jsonpath='{{.items[*].metadata.name}}'"
        )
        if not list_output.strip() or "[ERROR]" in list_output:
            return "No evicted pods found."
        pod_names = list_output.strip().split()
        results = []
        for pod_name in pod_names:
            result = _run(f"kubectl delete pod {pod_name} -n {ns}")
            results.append(f"{pod_name}: {result}")
        return "\n".join(results)

    return f"[ERROR] Unknown tool: {name}"


# ── Entry point ───────────────────────────────────────────────────────────────

async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
