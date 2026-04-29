"""
MCP Client for vlogs-mcp and vcpc-global-select servers.

Note: vcpc-global-select requires tenant '1000' passed as a tool argument
(e.g. {"tenant": "1000"}) on every call_tool() invocation. Using ?tenant=1000
as a URL param exposes only 1 metric; the tool argument unlocks all 2876.

Install dependencies:
    pip install mcp httpx
"""

import asyncio
import json
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

# ── Server configs ────────────────────────────────────────────────────────────

VLOGS_MCP = {
    "url": "https://vmauth-vcmp-auth-victoria-metrics.apps.vcmp.ws.vici.verizon.com/mcp",
    "headers": {
        "Authorization": "Bearer eyJhbGsudyfgaieurygfkhfbvcreuaite76ft34yvdfvkcuayef76tg349fabderufgearhgfLCJ2ZXJzaW9uIjoiMSIsInN0dWZmIjoxNTE2MjM5MDIyfQ.WLz02mk1B5BUPVSw64Ii4X48fvdCImuNNkL8EyYMVkE"
    },
}

VCPC_GLOBAL_SELECT = {
    # tenant=1000 must be passed as a tool argument — URL param alone does not
    # expose the full metric catalog (only kube_persistentvolumeclaim_info visible).
    "url": "https://vmauth-vcmp-auth-victoria-metrics.apps.vcmp.ws.vici.verizon.com/mcp",
    "headers": {
        "Authorization": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJrfuis6eygwfd74q349fabderufgearhgfLCJ2ZXJzaW9uIjoiMSIsInN0dWZmIjoxNTE2MjM5MDIyfQ.WLz02mk1B5BUPVSw64Ii4X48fvdCImuNNkL8EyYMVkE"
    },
    "tenant": "1000",
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _pp(label: str, data: Any) -> None:
    """Pretty-print a labelled value."""
    print(f"\n{'─' * 60}")
    print(f"  {label}")
    print(f"{'─' * 60}")
    print(json.dumps(data, indent=2, default=str))


async def list_tools(session: ClientSession) -> list[dict]:
    """Return a list of available tools from the server."""
    result = await session.list_tools()
    return [{"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
            for t in result.tools]


async def call_tool(session: ClientSession, tool_name: str, arguments: dict) -> Any:
    """Call a named tool and return the content."""
    result = await session.call_tool(tool_name, arguments=arguments)
    return [c.text if hasattr(c, "text") else c for c in result.content]


# ── Per-server sessions ───────────────────────────────────────────────────────

async def explore_vlogs_mcp() -> None:
    print("\n\n══════════════════════════════════════════════════════")
    print("  SERVER: vlogs-mcp")
    print("══════════════════════════════════════════════════════")

    async with streamablehttp_client(
        VLOGS_MCP["url"],
        headers=VLOGS_MCP["headers"],
        httpx_client_factory=lambda **kwargs: httpx.AsyncClient(verify=False, **kwargs),
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("  Initialized successfully")

            tools = await list_tools(session)
            _pp("Available tools", tools)

            # ── Example: call the first tool if any exist ────────────────
            if tools:
                first = tools[0]
                print(f"\n  [demo] Calling first tool: {first['name']} (no args)")
                try:
                    result = await call_tool(session, first["name"], {})
                    _pp(f"Result of {first['name']}", result)
                except Exception as exc:
                    print(f"  Tool call failed: {exc}")


async def explore_vcpc_global_select() -> None:
    print("\n\n══════════════════════════════════════════════════════")
    print("  SERVER: vcpc-global-select  (tenant=1000 as tool arg)")
    print("══════════════════════════════════════════════════════")

    tenant = VCPC_GLOBAL_SELECT["tenant"]

    async with streamablehttp_client(
        VCPC_GLOBAL_SELECT["url"],
        headers=VCPC_GLOBAL_SELECT["headers"],
        httpx_client_factory=lambda **kwargs: httpx.AsyncClient(verify=False, **kwargs),
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("  Initialized successfully")

            tools = await list_tools(session)
            _pp("Available tools", tools)

            # ── Example: query metrics (always pass tenant="1000") ────────
            # result = await call_tool(session, "query", {
            #     "query": 'kube_pod_status_phase{namespace="cpd"}',
            #     "tenant": tenant,
            # })
            # _pp("Metrics result", result)

            if tools:
                first = tools[0]
                print(f"\n  [demo] Calling first tool: {first['name']} (tenant={tenant})")
                try:
                    result = await call_tool(session, first["name"], {"tenant": tenant})
                    _pp(f"Result of {first['name']}", result)
                except Exception as exc:
                    print(f"  Tool call failed: {exc}")


# ── Entry point ───────────────────────────────────────────────────────────────

async def main() -> None:
    await explore_vlogs_mcp()
    await explore_vcpc_global_select()


if __name__ == "__main__":
    asyncio.run(main())
