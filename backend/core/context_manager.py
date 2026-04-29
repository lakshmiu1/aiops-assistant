"""
In-memory session store for conversation history.

Enforces two limits:
  - MAX_MESSAGES  : hard cap on message count (keeps system msg)
  - MAX_CTX_TOKENS: estimated token budget; oldest non-system messages are
                    dropped until the total fits (system msg always kept)
  - MAX_TOOL_RESULT_CHARS: individual tool results truncated at this length
    to prevent a single large MCP response from consuming the whole window.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Any

log = logging.getLogger(__name__)

MAX_MESSAGES = 50
MAX_CTX_TOKENS = 180_000       # leave ~20k headroom below 200k model limit
MAX_TOOL_RESULT_CHARS = 12_000  # ~3k tokens per tool result


def _estimate_tokens(msg: dict) -> int:
    """Rough token estimate: JSON-serialised length / 4."""
    try:
        return len(json.dumps(msg, ensure_ascii=False)) // 4
    except Exception:
        return len(str(msg)) // 4


class ContextManager:
    def __init__(self) -> None:
        # session_id -> list of message dicts
        self._sessions: dict[str, list[dict[str, Any]]] = defaultdict(list)

    # ── Write ─────────────────────────────────────────────────────────────────

    def add_message(
        self,
        session_id: str,
        role: str,
        content: Any,
        *,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        tool_calls: list[dict] | None = None,
    ) -> None:
        # Truncate large tool results before storing
        if role == "tool" and isinstance(content, str) and len(content) > MAX_TOOL_RESULT_CHARS:
            content = content[:MAX_TOOL_RESULT_CHARS] + "\n…[truncated]"

        msg: dict[str, Any] = {"role": role, "content": content}
        if tool_call_id is not None:
            msg["tool_call_id"] = tool_call_id
        if tool_name is not None:
            msg["name"] = tool_name
        if tool_calls is not None:
            msg["tool_calls"] = tool_calls

        self._sessions[session_id].append(msg)
        self._trim(session_id)

    def _trim(self, session_id: str) -> None:
        msgs = self._sessions[session_id]

        system = [m for m in msgs if m["role"] == "system"]
        others = [m for m in msgs if m["role"] != "system"]

        # 1. Message-count cap
        max_others = MAX_MESSAGES - len(system)
        if len(others) > max_others:
            others = others[-max_others:]

        # 2. Token-budget cap: drop oldest *exchange* until estimated total fits.
        # An exchange is one user turn + all following assistant/tool messages
        # up to (but not including) the next user message.  Dropping in full
        # exchanges prevents orphaned tool / assistant messages that make the
        # API reject the request.
        sys_tokens = sum(_estimate_tokens(m) for m in system)
        budget = MAX_CTX_TOKENS - sys_tokens
        while others and sum(_estimate_tokens(m) for m in others) > budget:
            # Find the end of the first exchange (next user msg index > 0)
            cut = 1
            while cut < len(others) and others[cut]["role"] != "user":
                cut += 1
            dropped, others = others[:cut], others[cut:]
            log.debug(
                "Context trim: dropped %d-message exchange, ~%d tokens remaining",
                len(dropped),
                sum(_estimate_tokens(m) for m in others),
            )

        self._sessions[session_id] = system + others

    # ── Read ──────────────────────────────────────────────────────────────────

    def get_openai_format(self, session_id: str) -> list[dict[str, Any]]:
        """Return the full message list ready for an OpenAI-compatible API."""
        return list(self._sessions[session_id])

    def clear(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)


context_manager = ContextManager()
