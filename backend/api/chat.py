"""
Chat API — WebSocket (/ws/chat/{session_id}) and POST (/api/chat).

WebSocket protocol
──────────────────
Client → Server:  {"type": "message", "content": "..."}

Server → Client:
  {"type": "tool_start", "tool_name": "...", "args": {...}}
  {"type": "tool_end",   "tool_name": "...", "result_preview": "...", "error": false}
  {"type": "token",      "content": "..."}
  {"type": "done"}
  {"type": "error",      "message": "..."}
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from core.context_manager import context_manager
from llm.inference_client import run_react_loop
from llm.prompt_builder import build_system_message, build_tools_array
from servers.orchestrator import orchestrator

log = logging.getLogger(__name__)
router = APIRouter()


# ── Shared helper ─────────────────────────────────────────────────────────────

async def _process_message(
    session_id: str,
    user_content: str,
    send_json,        # async callable(dict)
) -> str:
    """
    Core ReAct loop.  Sends WebSocket-style events via `send_json`.
    Returns the full assistant response text.
    """
    # Ensure system message exists for new sessions
    history = context_manager.get_openai_format(session_id)
    if not history or history[0]["role"] != "system":
        context_manager.add_message(session_id, **build_system_message())

    # Record user turn
    context_manager.add_message(session_id, role="user", content=user_content)

    tools = build_tools_array(orchestrator.list_all_tools())
    messages = context_manager.get_openai_format(session_id)

    full_response = []

    async def on_tool_start(tool_name: str, args: dict) -> None:
        await send_json({"type": "tool_start", "tool_name": tool_name, "args": args})

    async def on_tool_end(tool_name: str, preview: str, *, error: bool = False) -> None:
        await send_json(
            {
                "type": "tool_end",
                "tool_name": tool_name,
                "result_preview": preview,
                "error": error,
            }
        )

    async def tool_dispatcher(tool_name: str, args: dict) -> Any:
        return await orchestrator.call_tool(tool_name, args)

    try:
        async for token in run_react_loop(
            messages=messages,
            tools=tools,
            tool_dispatcher=tool_dispatcher,
            on_tool_start=on_tool_start,
            on_tool_end=on_tool_end,
        ):
            full_response.append(token)
            await send_json({"type": "token", "content": token})

        await send_json({"type": "done"})

    except Exception as exc:
        log.exception("Error in ReAct loop for session %s", session_id)
        await send_json({"type": "error", "message": str(exc)})

    # Persist assistant response
    response_text = "".join(full_response)
    if response_text:
        context_manager.add_message(session_id, role="assistant", content=response_text)

    return response_text


# ── WebSocket ─────────────────────────────────────────────────────────────────

@router.websocket("/ws/chat/{session_id}")
async def ws_chat(websocket: WebSocket, session_id: str):
    await websocket.accept()
    log.info("WebSocket connected: session=%s", session_id)

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Invalid JSON"})
                continue

            if payload.get("type") != "message":
                await websocket.send_json(
                    {"type": "error", "message": "Expected {type: 'message', content: '...'}"}
                )
                continue

            content = payload.get("content", "").strip()
            if not content:
                continue

            await _process_message(
                session_id=session_id,
                user_content=content,
                send_json=websocket.send_json,
            )

    except WebSocketDisconnect:
        log.info("WebSocket disconnected: session=%s", session_id)
    except Exception as exc:
        log.exception("Unexpected WebSocket error: session=%s", session_id)
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass


# ── POST /api/chat ────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    session_id: str
    content: str


class ChatResponse(BaseModel):
    session_id: str
    response: str


@router.post("/api/chat", response_model=ChatResponse)
async def post_chat(req: ChatRequest):
    collected: list[dict] = []

    async def send_json(msg: dict) -> None:
        collected.append(msg)

    response_text = await _process_message(
        session_id=req.session_id,
        user_content=req.content,
        send_json=send_json,
    )

    return ChatResponse(session_id=req.session_id, response=response_text)
