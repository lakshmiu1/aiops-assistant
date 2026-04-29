"""
Tool router — bridges LLM tool_call dicts to the MCP orchestrator.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from servers.orchestrator import orchestrator

log = logging.getLogger(__name__)


@dataclass
class ToolResult:
    tool_call_id: str
    tool_name: str
    content: str
    error: bool = False


async def dispatch_tool(tool_call: dict[str, Any]) -> ToolResult:
    """
    Parse a raw tool_call dict from the vLLM response and route it through
    the MCP orchestrator.
    """
    tc_id = tool_call.get("id", "")
    function = tool_call.get("function", {})
    tool_name = function.get("name", "")
    raw_args = function.get("arguments", "{}")

    try:
        args = json.loads(raw_args)
    except json.JSONDecodeError as exc:
        log.warning("Failed to parse tool arguments for %r: %s", tool_name, exc)
        return ToolResult(
            tool_call_id=tc_id,
            tool_name=tool_name,
            content=f"Argument parse error: {exc}",
            error=True,
        )

    try:
        result = await orchestrator.call_tool(tool_name, args)
        content = "\n".join(result) if isinstance(result, list) else str(result)
        return ToolResult(tool_call_id=tc_id, tool_name=tool_name, content=content)
    except Exception as exc:
        log.exception("MCP tool call failed: %r", tool_name)
        return ToolResult(
            tool_call_id=tc_id,
            tool_name=tool_name,
            content=f"Tool execution error: {exc}",
            error=True,
        )
