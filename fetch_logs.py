"""
Fetch logs from stablcurco3-2 / cpd namespace for the last 15 minutes
via the vlogs MCP server and write them to a timestamped log file.

Usage:
    cd opsmonitoring
    uv run fetch_logs.py          # uses mcp_client.py credentials
    # or
    python fetch_logs.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

# ── Credentials (same as mcp_client.py) ──────────────────────────────────────

VLOGS_URL = (
    "https://vmauth-vcmp-auth-victoria-metrics.apps.vcmp.ws.vici.verizon.com/mcp"
)
VLOGS_TOKEN = (
    "eyJhbGsudyfgaieurygfkhfbvcreuaite76ft34yvdfvkcuayef76tg349fabderufgearhgf"
    "LCJ2ZXJzaW9uIjoiMSIsInN0dWZmIjoxNTE2MjM5MDIyfQ."
    "WLz02mk1B5BUPVSw64Ii4X48fvdCImuNNkL8EyYMVkE"
)

# ── Query parameters ──────────────────────────────────────────────────────────

HOSTNAME  = "stablcurco3-2"
NAMESPACE = "cpd"
MINUTES   = 15
LOG_LIMIT = 5000          # max log lines to fetch

# ── Helpers ───────────────────────────────────────────────────────────────────

def _httpx_factory(**kwargs) -> httpx.AsyncClient:
    """Bypass HTTPS_PROXY — MCP servers are internal."""
    for key in ("verify", "proxy", "proxies", "trust_env"):
        kwargs.pop(key, None)
    return httpx.AsyncClient(verify=False, proxy=None, trust_env=False, **kwargs)


def _rfc3339(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _time_range(minutes: int) -> tuple[str, str]:
    end   = datetime.now(timezone.utc)
    start = end - timedelta(minutes=minutes)
    return _rfc3339(start), _rfc3339(end)


def _text(content_item) -> str:
    return content_item.text if hasattr(content_item, "text") else str(content_item)


# ── Core logic ────────────────────────────────────────────────────────────────

async def fetch_logs() -> None:
    start, end = _time_range(MINUTES)

    # LogsQL: exact-match on confirmed field names.
    # datacenter = cluster name (e.g. "stablcurco3-2")
    # objectRef.namespace = K8s namespace in audit logs (e.g. "cpd")
    query = f'datacenter:="{HOSTNAME}" AND objectRef.namespace:="{NAMESPACE}"'

    print(f"Time range : {start}  →  {end}")
    print(f"Query      : {query}")
    print(f"Connecting to vlogs MCP …")

    headers = {"Authorization": f"Bearer {VLOGS_TOKEN}"}

    async with streamablehttp_client(
        VLOGS_URL,
        headers=headers,
        httpx_client_factory=_httpx_factory,
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("Connected.\n")

            # ── 1. Discover available tools ──────────────────────────────────
            tools_result = await session.list_tools()
            tool_names   = [t.name for t in tools_result.tools]
            print(f"Available tools: {tool_names}\n")

            # ── 2. Pick the best log-fetch tool ──────────────────────────────
            # VictoriaLogs MCP typically exposes one of these:
            CANDIDATES = ["query", "hits", "select_logs", "logs", "query_logs", "log_query", "search"]
            chosen = next((n for n in CANDIDATES if n in tool_names), None)

            if chosen is None:
                print(
                    "ERROR: None of the expected log-fetch tools found.\n"
                    f"       Available: {tool_names}\n"
                    "       Edit CANDIDATES in this script to match."
                )
                # Dump full tool schemas to help diagnose
                for t in tools_result.tools:
                    print(f"\n  Tool: {t.name}")
                    print(f"  Desc: {t.description}")
                    print(f"  Schema: {json.dumps(t.inputSchema, indent=4)}")
                sys.exit(1)

            print(f"Using tool: {chosen!r}")

            # Print schema so we know what params it accepts
            chosen_tool = next(t for t in tools_result.tools if t.name == chosen)
            print(f"Schema: {json.dumps(chosen_tool.inputSchema, indent=2)}\n")

            # ── 3. Call the tool ─────────────────────────────────────────────
            args: dict = {
                "query": query,
                "start": start,
                "end":   end,
                "limit": LOG_LIMIT,
            }

            raw_result = await session.call_tool(chosen, arguments=args)
            raw_text   = [_text(c) for c in raw_result.content]

    # ── 4. Parse and write output ─────────────────────────────────────────────
    ts_str    = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path  = Path(f"logs_{HOSTNAME}_{NAMESPACE}_{ts_str}.log")

    lines_written = 0
    with out_path.open("w", encoding="utf-8") as fh:
        fh.write(f"# Logs: hostname={HOSTNAME}  namespace={NAMESPACE}\n")
        fh.write(f"# Time range: {start} → {end}  ({MINUTES}m)\n")
        fh.write(f"# Query: {query}\n")
        fh.write(f"# Fetched: {datetime.now(timezone.utc).isoformat()}\n")
        fh.write("#" + "─" * 78 + "\n\n")

        for chunk in raw_text:
            # Each chunk may be: NDJSON, a JSON array, a JSON object, or plain text
            entries = []
            try:
                parsed = json.loads(chunk)
                if isinstance(parsed, list):
                    entries = parsed
                elif isinstance(parsed, dict):
                    entries = [parsed]
                else:
                    fh.write(str(parsed) + "\n")
                    lines_written += 1
                    continue
            except (json.JSONDecodeError, TypeError):
                # Try NDJSON (one JSON object per line)
                ndjson_entries = []
                all_parsed = True
                for raw_line in chunk.splitlines():
                    raw_line = raw_line.strip()
                    if not raw_line:
                        continue
                    try:
                        ndjson_entries.append(json.loads(raw_line))
                    except (json.JSONDecodeError, TypeError):
                        all_parsed = False
                        break
                if all_parsed and ndjson_entries:
                    entries = ndjson_entries
                else:
                    fh.write(chunk + "\n")
                    lines_written += len(chunk.splitlines())
                    continue

            for entry in entries:
                ts  = entry.get("_time", "")
                msg = entry.get("_msg", entry.get("message", ""))
                extras = {k: v for k, v in entry.items()
                          if k not in ("_time", "_msg", "message")}
                extra_str = "  ".join(f"{k}={v}" for k, v in extras.items())
                line = f"{ts}  {extra_str}  {msg}\n" if extra_str else f"{ts}  {msg}\n"
                fh.write(line)
                lines_written += 1

    print(f"\nWrote {lines_written} log lines → {out_path.resolve()}")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    asyncio.run(fetch_logs())
