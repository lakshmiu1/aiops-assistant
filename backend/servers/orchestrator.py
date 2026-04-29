"""
MCP Orchestrator — routes tool calls to the correct MCP server.

Reuses the exact pattern from mcp_client.py:
  streamablehttp_client + verify=False httpx factory + bearer auth headers.

Connection strategy: the tool index is built once at startup via short-lived
connections. Each call_tool() opens a fresh connection, calls the tool, and
closes — this avoids stale-connection errors after the LLM takes time to
respond between tool calls.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from config import settings

log = logging.getLogger(__name__)


def _httpx_factory(**kwargs) -> httpx.AsyncClient:
    # MCP servers are internal — always bypass any corporate proxy.
    # Pop keys we override to avoid duplicate-keyword TypeError.
    for key in ("verify", "proxy", "proxies", "trust_env"):
        kwargs.pop(key, None)
    return httpx.AsyncClient(verify=False, proxy=None, trust_env=False, **kwargs)


@asynccontextmanager
async def _session(url: str, token: str):
    """Open a fresh MCP session, yield it, then close it."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with streamablehttp_client(url, headers=headers, httpx_client_factory=_httpx_factory) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


class MCPOrchestrator:
    def __init__(self) -> None:
        self._tool_index: dict[str, str] = {}   # tool_name → "vlogs" | "vcpc"
        self._tools: list[dict] = []
        self._server_configs: dict[str, tuple[str, str]] = {}  # label → (url, token)
        self._server_extra_args: dict[str, dict] = {}          # label → args to inject

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def startup(self) -> None:
        """Discover tools from all servers (short-lived connections)."""
        configs = []
        if settings.vlogs_url:
            configs.append(("vlogs", settings.vlogs_url, settings.vlogs_token))
        if settings.vcpc_url:
            configs.append(("vcpc", settings.vcpc_url, settings.vcpc_token))
            if settings.vcpc_tenant:
                self._server_extra_args["vcpc"] = {"tenant": settings.vcpc_tenant}

        for label, url, token in configs:
            self._server_configs[label] = (url, token)
            try:
                async with _session(url, token) as session:
                    result = await session.list_tools()
                    for t in result.tools:
                        tool_def = {
                            "name": t.name,
                            "description": t.description,
                            "inputSchema": t.inputSchema,
                        }
                        if t.name in self._tool_index:
                            # Duplicate name — remove old entry, last server wins
                            self._tools = [td for td in self._tools if td["name"] != t.name]
                            log.warning("Duplicate tool %r from %s overwriting previous", t.name, label)
                        self._tools.append(tool_def)
                        self._tool_index[t.name] = label
                log.info("Loaded %d tools from %s (total unique: %d)", len(result.tools), label, len(self._tools))
            except Exception as exc:
                # Unwrap ExceptionGroup (Python 3.11+ TaskGroup errors) to show root cause
                causes = getattr(exc, "exceptions", None)
                if causes:
                    for sub in causes:
                        log.error("Failed to load tools from %s: %s: %s", label, type(sub).__name__, sub)
                else:
                    log.error("Failed to load tools from %s: %s: %s", label, type(exc).__name__, exc)

        log.info("MCPOrchestrator ready — %d tools loaded", len(self._tools))

    async def shutdown(self) -> None:
        pass  # nothing to close — connections are per-call

    # ── Public API ────────────────────────────────────────────────────────────

    def list_all_tools(self) -> list[dict]:
        return list(self._tools)

    async def call_tool(self, tool_name: str, args: dict, *, server: str | None = None) -> Any:
        if server is not None:
            if server not in self._server_configs:
                raise ValueError(f"Unknown server: {server!r}")
        else:
            server = self._tool_index.get(tool_name)
        if server is None:
            raise ValueError(f"Unknown tool: {tool_name!r}")

        url, token = self._server_configs[server]
        extra = self._server_extra_args.get(server, {})
        merged_args = {**extra, **args}  # caller args take precedence
        log.debug("call_tool %r server=%s args=%s", tool_name, server, merged_args)
        async with _session(url, token) as session:
            result = await session.call_tool(tool_name, arguments=merged_args)
            content = [c.text if hasattr(c, "text") else str(c) for c in result.content]
            log.debug("call_tool %r → %d content items, first 200 chars: %s",
                      tool_name, len(content), (content[0][:200] if content else "<empty>"))
            return content


# Singleton used by the rest of the app
orchestrator = MCPOrchestrator()
