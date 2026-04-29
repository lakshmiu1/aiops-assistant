"""
OpenAI-compatible inference client targeting vLLM.

ReAct loop (max 8 iterations):
  1. Non-streaming call → if finish_reason == "tool_calls": dispatch tools, inject results, repeat.
  2. If finish_reason == "stop": switch to streaming call for the final answer.
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, AsyncGenerator

import httpx
from openai import APIStatusError, AsyncOpenAI, RateLimitError

from config import settings

log = logging.getLogger(__name__)

MAX_REACT_ITERATIONS = 8
_RATE_LIMIT_MAX_WAIT = 120  # seconds — cap sleep even if reset is far out
_WINDOW = 60.0              # sliding window size in seconds


class _RateLimiter:
    """Sliding-window rate limiter for RPM and TPM."""

    def __init__(self, rpm: int, tpm: int) -> None:
        self.rpm = rpm
        self.tpm = tpm
        self._req_times: collections.deque[float] = collections.deque()
        self._token_log: collections.deque[tuple[float, int]] = collections.deque()
        self._lock = asyncio.Lock()

    def _prune(self, now: float) -> None:
        while self._req_times and now - self._req_times[0] >= _WINDOW:
            self._req_times.popleft()
        while self._token_log and now - self._token_log[0][0] >= _WINDOW:
            self._token_log.popleft()

    async def acquire(self, estimated_tokens: int) -> None:
        """Block until both RPM and TPM budgets have room."""
        async with self._lock:
            while True:
                now = time.monotonic()
                self._prune(now)

                rpm_ok = len(self._req_times) < self.rpm
                used_tpm = sum(t for _, t in self._token_log)
                tpm_ok = used_tpm + estimated_tokens <= self.tpm

                if rpm_ok and tpm_ok:
                    self._req_times.append(now)
                    return

                # Compute sleep needed
                sleeps: list[float] = []
                if not rpm_ok:
                    sleeps.append(_WINDOW - (now - self._req_times[0]) + 0.05)
                if not tpm_ok and self._token_log:
                    sleeps.append(_WINDOW - (now - self._token_log[0][0]) + 0.05)

                wait = max(0.05, min(sleeps) if sleeps else 1.0)
                log.info(
                    "Rate limiter: RPM=%d/%d TPM=%d/%d — waiting %.1fs",
                    len(self._req_times), self.rpm, used_tpm, self.tpm, wait,
                )
                await asyncio.sleep(wait)

    def record_tokens(self, tokens: int) -> None:
        self._token_log.append((time.monotonic(), tokens))


# Module-level singleton; rebuilt if settings change (restart required).
_limiter: _RateLimiter | None = None


def _get_limiter() -> _RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = _RateLimiter(rpm=settings.llm_rpm, tpm=settings.llm_tpm)
    return _limiter


def _parse_reset_wait(error: RateLimitError) -> float:
    """Return seconds to wait based on 'Limit resets at' in the error message."""
    msg = str(error)
    m = re.search(r"Limit resets at:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC)", msg)
    if m:
        reset_dt = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S UTC").replace(
            tzinfo=timezone.utc
        )
        wait = (reset_dt - datetime.now(timezone.utc)).total_seconds()
        return max(1.0, min(wait + 2, _RATE_LIMIT_MAX_WAIT))
    return 30.0  # fallback


_RETRYABLE_STATUS = {502, 503, 504}
_MAX_TOOL_RESULT_CHARS = 12_000   # ~3k tokens per tool result
_MAX_CTX_TOKENS = 180_000         # leave ~20k headroom below 200k model limit


def _est(msg: dict) -> int:
    try:
        return len(json.dumps(msg, ensure_ascii=False)) // 4
    except Exception:
        return len(str(msg)) // 4


def _trim_to_budget(msgs: list[dict]) -> list[dict]:
    """Drop oldest exchanges from msgs until estimated tokens <= _MAX_CTX_TOKENS.

    System messages are never dropped.  An 'exchange' is a user message plus
    all following non-user messages up to the next user message — dropped as a
    unit to avoid leaving orphaned tool/assistant messages.
    """
    system = [m for m in msgs if m["role"] == "system"]
    others = [m for m in msgs if m["role"] != "system"]
    budget = _MAX_CTX_TOKENS - sum(_est(m) for m in system)

    while others and sum(_est(m) for m in others) > budget:
        cut = 1
        while cut < len(others) and others[cut]["role"] != "user":
            cut += 1
        dropped, others = others[:cut], others[cut:]
        log.debug("Trimmed %d messages from context to stay within token budget", len(dropped))

    return system + others


async def _llm_call_with_retry(client: AsyncOpenAI, **kwargs):
    """Wrap chat.completions.create with proactive rate limiting and retry.

    Retries on:
      - 429 RateLimitError  — waits until the reset timestamp (or 30s fallback)
      - 502/503/504          — exponential backoff (2s, 4s, 8s)
    """
    limiter = _get_limiter()
    is_stream = kwargs.get("stream", False)
    estimated = settings.llm_max_tokens  # conservative pre-call estimate

    for attempt in range(4):
        await limiter.acquire(estimated)
        try:
            result = await client.chat.completions.create(**kwargs)
            if not is_stream and hasattr(result, "usage") and result.usage:
                limiter.record_tokens(result.usage.total_tokens)
            else:
                limiter.record_tokens(estimated)
            return result
        except RateLimitError as exc:
            wait = _parse_reset_wait(exc)
            log.warning(
                "Rate limit (attempt %d/4). Waiting %.0fs. %s",
                attempt + 1, wait, exc,
            )
            if attempt == 3:
                raise
            await asyncio.sleep(wait)
        except APIStatusError as exc:
            if exc.status_code not in _RETRYABLE_STATUS:
                raise
            wait = 2.0 ** (attempt + 1)  # 2s, 4s, 8s
            log.warning(
                "Gateway error %d (attempt %d/4). Retrying in %.0fs. %s",
                exc.status_code, attempt + 1, wait, exc,
            )
            if attempt == 3:
                raise
            await asyncio.sleep(wait)


def _make_client() -> AsyncOpenAI:
    """Build an AsyncOpenAI client that skips TLS verification (same as MCP pattern)."""
    http_client = httpx.AsyncClient(
        verify=False,
        proxy=None,
        trust_env=False,
        timeout=httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0),
    )
    return AsyncOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        http_client=http_client,
        max_retries=0,
    )


async def run_react_loop(
    messages: list[dict],
    tools: list[dict],
    tool_dispatcher,  # async callable(tool_name, args) -> list[str]
    on_tool_start=None,  # async callable(tool_name, args)
    on_tool_end=None,    # async callable(tool_name, result_preview)
) -> AsyncGenerator[str, None]:
    """
    Run the ReAct loop.  Yields text tokens from the final streaming answer.
    Calls on_tool_start / on_tool_end callbacks for each tool invocation.
    """
    client = _make_client()
    current_messages = list(messages)
    final_content: str | None = None

    for iteration in range(MAX_REACT_ITERATIONS):
        log.debug("ReAct iteration %d — %d messages", iteration, len(current_messages))

        # ── Non-streaming call (tool calls must be complete JSON) ──────────
        current_messages = _trim_to_budget(current_messages)
        response = await _llm_call_with_retry(
            client,
            model=settings.llm_model,
            messages=current_messages,
            tools=tools or None,
            tool_choice="auto" if tools else None,
            max_tokens=settings.llm_max_tokens,
            temperature=settings.llm_temperature,
            stream=False,
        )

        choice = response.choices[0]
        finish_reason = choice.finish_reason
        assistant_msg = choice.message

        # Add assistant message to history
        asst_dict: dict[str, Any] = {
            "role": "assistant",
            "content": assistant_msg.content or "",
        }
        if assistant_msg.tool_calls:
            asst_dict["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in assistant_msg.tool_calls
            ]
        current_messages.append(asst_dict)

        if finish_reason == "tool_calls" and assistant_msg.tool_calls:
            # Dispatch all tool calls, then loop
            for tc in assistant_msg.tool_calls:
                tool_name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments)
                except json.JSONDecodeError:
                    args = {}

                log.info("Calling tool %r with args %s", tool_name, args)

                if on_tool_start:
                    await on_tool_start(tool_name, args)

                try:
                    result = await tool_dispatcher(tool_name, args)
                    result_text = "\n".join(result) if isinstance(result, list) else str(result)
                    error = False
                except Exception as exc:
                    result_text = f"Tool error: {exc}"
                    error = True

                preview = result_text[:200] + ("…" if len(result_text) > 200 else "")
                if on_tool_end:
                    await on_tool_end(tool_name, preview, error=error)

                if len(result_text) > _MAX_TOOL_RESULT_CHARS:
                    result_text = result_text[:_MAX_TOOL_RESULT_CHARS] + "\n…[truncated]"

                current_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tool_name,
                        "content": result_text,
                    }
                )

            continue  # next ReAct iteration

        # ── finish_reason == "stop" — capture content and break ───────────
        final_content = assistant_msg.content or ""
        break

    # Yield the final answer — use the non-streaming content if available,
    # otherwise fall back to a streaming call (loop exhausted all iterations).
    if final_content is not None:
        log.debug("Yielding final answer from non-streaming response")
        yield final_content
        return

    log.debug("Streaming final answer (fallback after max iterations)")
    current_messages = _trim_to_budget(current_messages)
    stream = await _llm_call_with_retry(
        client,
        model=settings.llm_model,
        messages=current_messages,
        tools=tools or None,
        tool_choice="auto" if tools else None,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
        stream=True,
    )

    async for chunk in stream:
        delta = chunk.choices[0].delta if chunk.choices else None
        if delta and delta.content:
            yield delta.content
