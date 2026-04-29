"""
AIOps Monitoring Assistant — FastAPI application entry point.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from servers.orchestrator import orchestrator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("Starting up — connecting to MCP servers …")
    for attempt in range(1, 4):
        if attempt > 1:
            log.warning("Tool count low (%d), retrying in 3s… (attempt %d/3)",
                        len(orchestrator.list_all_tools()), attempt)
            await asyncio.sleep(3)
            orchestrator._tools.clear()
            orchestrator._tool_index.clear()
        await orchestrator.startup()
        if len(orchestrator.list_all_tools()) >= 20:
            break
    yield
    log.info("Shutting down — closing MCP connections …")
    await orchestrator.shutdown()


app = FastAPI(title="AIOps Monitoring Assistant", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount routers
from api.chat import router as chat_router  # noqa: E402
from api.dashboard import router as dashboard_router  # noqa: E402
app.include_router(chat_router)
app.include_router(dashboard_router)


@app.get("/health")
async def health():
    tools = orchestrator.list_all_tools()
    return {"status": "ok", "tools_count": len(tools)}


@app.get("/debug/tools")
async def debug_tools():
    """List all loaded tool names and which server they map to."""
    return {
        "tools": [t["name"] for t in orchestrator.list_all_tools()],
        "index": orchestrator._tool_index,
    }


@app.get("/debug/call")
async def debug_call(tool: str, args: str = "{}"):
    """Call any MCP tool with JSON args and return the raw response.

    Example:
      /debug/call?tool=tsdb_status
      /debug/call?tool=hits&args={"query":"*","start":"2026-03-25T00:00:00Z","end":"2026-03-25T01:00:00Z","step":"5m"}
    """
    import json as _json
    try:
        parsed_args = _json.loads(args)
    except _json.JSONDecodeError as e:
        return {"error": f"Invalid JSON in args: {e}"}
    try:
        result = await orchestrator.call_tool(tool, parsed_args)
        return {"tool": tool, "args_sent": {**orchestrator._server_extra_args.get(orchestrator._tool_index.get(tool, ""), {}), **parsed_args}, "result": result}
    except Exception as exc:
        return {"error": type(exc).__name__, "detail": str(exc)}


@app.get("/debug/pac")
async def debug_pac():
    """Evaluate the PAC file and find the proxy for the LLM endpoint."""
    import re
    import httpx as _httpx
    pac_url = "http://pac.win.vzwnet.com/auto?casb=2&mac=1&un=umarala&cn=njbamacl748"
    try:
        async with _httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(pac_url)
            pac_text = r.text
        # Extract all PROXY directives mentioned in the PAC file
        proxies_found = re.findall(r'PROXY\s+([\w\.\-]+:\d+)', pac_text)
        return {
            "proxies_in_pac": list(dict.fromkeys(proxies_found)),
            "pac_snippet": pac_text[:3000],
        }
    except Exception as exc:
        return {"error": str(exc)}


@app.get("/debug/llm")
async def debug_llm():
    """Test raw httpx connectivity to the LLM endpoint."""
    import httpx
    timeout = httpx.Timeout(connect=8.0, read=15.0, write=8.0, pool=8.0)
    try:
        async with httpx.AsyncClient(verify=False, proxy=None, trust_env=False, timeout=timeout) as client:
            r = await client.get(
                f"{settings.llm_base_url}/models",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            )
            return {"status": r.status_code}
    except Exception as exc:
        return {"error": type(exc).__name__, "detail": str(exc)[:200]}
