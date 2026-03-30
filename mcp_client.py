"""
tools/mcp_client.py — Thin async wrapper around the Python MCP SDK.

The MCP server here is a lightweight stdio server (kubectl_mcp_server.py)
that exposes kubectl operations as MCP tools.  We use the SDK's
StdioServerParameters to launch and communicate with it in-process.
"""
from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

import structlog
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from config import settings

log = structlog.get_logger(__name__)


class MCPKubectlClient:
    """
    Manages a persistent MCP session to the kubectl tool server.

    Usage:
        async with MCPKubectlClient() as client:
            result = await client.call_tool("get_pod_logs", {"namespace": "default", "pod": "my-pod"})
    """

    def __init__(self) -> None:
        self._session: ClientSession | None = None
        self._stdio_cm = None
        self._read = None
        self._write = None

    async def __aenter__(self) -> "MCPKubectlClient":
        kubeconfig_path = os.path.expanduser(settings.kubeconfig_path)
        server_params = StdioServerParameters(
            command=sys.executable,
            args=["kubectl_mcp_server.py"],
            env={**os.environ, "KUBECONFIG": kubeconfig_path},
        )
        self._stdio_cm = stdio_client(server_params)
        self._read, self._write = await self._stdio_cm.__aenter__()
        self._session = ClientSession(self._read, self._write)
        await self._session.__aenter__()
        await self._session.initialize()
        log.info("mcp_session_started")
        return self

    async def __aexit__(self, *args: Any) -> None:
        if self._session:
            try:
                await self._session.__aexit__(*args)
            except BaseException as e:
                log.warning("mcp_session_close_error", error=str(e))
        if self._stdio_cm:
            try:
                await self._stdio_cm.__aexit__(*args)
            except BaseException as e:
                log.warning("mcp_stdio_close_error", error=str(e))
        log.info("mcp_session_closed")

    async def list_tools(self) -> list[dict]:
        """Return all tools exposed by the MCP server."""
        response = await self._session.list_tools()
        return [t.model_dump() for t in response.tools]

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        """
        Call a single MCP tool and return its text output.
        Raises RuntimeError on tool-level errors.
        """
        log.info("mcp_tool_call", tool=tool_name, args=arguments)
        result = await asyncio.wait_for(
            self._session.call_tool(tool_name, arguments),
            timeout=settings.kubectl_timeout,
        )
        if result.isError:
            error_text = " ".join(
                c.text for c in result.content if hasattr(c, "text")
            )
            log.error("mcp_tool_error", tool=tool_name, error=error_text)
            raise RuntimeError(f"Tool '{tool_name}' failed: {error_text}")

        output = " ".join(c.text for c in result.content if hasattr(c, "text"))
        log.info("mcp_tool_success", tool=tool_name, output_len=len(output))
        return output
