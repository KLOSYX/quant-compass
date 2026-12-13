"""Local in-process Agent Runtime: streaming LLM calls, whitelisted tools, and turn lifecycle."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from uuid import UUID, uuid4

from agent.context_summary import format_context_header
from agent.instructions import INSTRUCTIONS
from agent.model_adapters import ToolAction, upstream_error
from agent.registry import WORKBENCH_TOOLS
from agent.tools import LocalTool, ToolCall, encode_json, execute_bounded, tool_failure
from agent.turn import BridgeError, ManagedSession, ManagedTurn, TERMINAL_STATES

logger = logging.getLogger(__name__)

MAX_TOOLS = 32
MAX_STEPS = 20
MAX_HISTORY_MESSAGES = 80
TOOL_TIMEOUT = 30
TURN_TIMEOUT = 240

__all__ = [
    "AgentBridge",
    "LocalAgentRuntime",
    "MAX_STEPS",
    "MAX_TOOLS",
    "TOOL_TIMEOUT",
    "TURN_TIMEOUT",
    "upstream_error",
]


def trim_history(history: list[dict], limit: int = MAX_HISTORY_MESSAGES) -> list[dict]:
    """Keep at most `limit` messages while always starting on a complete user turn."""
    if len(history) <= limit:
        return list(history)
    start = len(history) - limit
    while start < len(history) and history[start].get("role") != "user":
        start += 1
    if start < len(history):
        return list(history[start:])
    # Fallback: keep the latest user turn even if a single turn exceeds `limit`.
    for idx in range(len(history) - 1, -1, -1):
        if history[idx].get("role") == "user":
            return list(history[idx:])
    return []


class LocalAgentRuntime:
    """Self-contained local tool-calling runtime backed by any stateless LLM adapter."""

    def __init__(
        self,
        adapter,
        tools: Iterable[LocalTool] = WORKBENCH_TOOLS,
        *,
        worker_slots: asyncio.Semaphore | None = None,
    ):
        self._adapter = adapter
        self._tools = {tool.name: tool for tool in tools}
        self._worker_slots = worker_slots or asyncio.Semaphore(2)

    @property
    def tools(self) -> tuple[LocalTool, ...]:
        return tuple(self._tools.values())

    async def close(self) -> None:
        await self._adapter.close()

    def start(
        self,
        session: ManagedSession,
        request_id: UUID,
        context,
        message: str,
    ) -> ManagedTurn:
        turn = session.reserve(request_id, context)
        turn.deadline = asyncio.get_running_loop().time() + TURN_TIMEOUT
        turn.task = asyncio.create_task(self._drive(session, turn, message))
        return turn

    def recover(self, session: ManagedSession, request_id: UUID) -> ManagedTurn:
        turn = session.turns.get(request_id)
        if turn is None:
            raise BridgeError("TURN_NOT_FOUND", "The requested turn is unavailable.")
        return turn

    async def cancel(self, session: ManagedSession, request_id: UUID) -> str:
        turn = session.turns.get(request_id)
        if turn is None or (session.active is not None and session.active is not turn):
            raise BridgeError(
                "TURN_MISMATCH", "The request does not match the active turn."
            )
        if turn.status in TERMINAL_STATES:
            return turn.status
        turn.cancel_requested = True
        task = turn.task
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except (asyncio.CancelledError, TimeoutError, Exception):
                pass
        if turn.status not in TERMINAL_STATES:
            session.finish(turn, "cancelled")
        return turn.status

    async def delete(self, session: ManagedSession) -> None:
        if session.active is not None or session.deleting:
            raise BridgeError(
                "TURN_ACTIVE", "Finish the active turn before clearing the session."
            )
        session.deleting = True
        try:
            async with session.control:
                session.history.clear()
        finally:
            session.deleting = False

    async def _run_tool(self, turn: ManagedTurn, action: ToolAction) -> ToolCall:
        tool = self._tools.get(action.name)
        if tool is None:
            return ToolCall.from_action(
                action, tool_failure("TOOL_NOT_ALLOWED", "This tool is unavailable.")
            )
        identifier = uuid4().hex
        turn.emit("tool_start", tool=tool.name, tool_id=identifier)
        acquired = False
        try:
            async with asyncio.timeout(TOOL_TIMEOUT):
                await self._worker_slots.acquire()
                acquired = True
                if turn.cancel_requested or turn.status in TERMINAL_STATES:
                    return ToolCall.from_action(
                        action,
                        tool_failure("TURN_STOPPED", "The turn has stopped."),
                        tool_id=identifier,
                    )
                worker = asyncio.create_task(
                    asyncio.to_thread(
                        execute_bounded, tool, turn.context, action.arguments
                    )
                )
                worker.add_done_callback(lambda _: self._worker_slots.release())
                acquired = False
                outcome = await asyncio.shield(worker)
        except TimeoutError:
            outcome = tool_failure(
                "TOOL_TIMEOUT", "The local tool timed out.", retryable=True
            )
        finally:
            if acquired:
                self._worker_slots.release()
        call = ToolCall.from_action(action, outcome, tool_id=identifier)
        if not turn.cancel_requested and turn.status not in TERMINAL_STATES:
            turn.emit("tool_result", **call.browser_card())
        return call

    async def _drive(
        self, session: ManagedSession, turn: ManagedTurn, message: str
    ) -> None:
        turn.status = "running"
        user_text = f"{format_context_header(turn.context)}\n{message}"
        working_history = [*session.history, {"role": "user", "content": user_text}]
        try:
            async with asyncio.timeout_at(turn.deadline):
                for step_index in range(MAX_STEPS):
                    if turn.cancel_requested:
                        session.finish(turn, "cancelled")
                        return

                    def on_text(delta: str, idx: int = step_index) -> None:
                        if (
                            not turn.cancel_requested
                            and turn.status not in TERMINAL_STATES
                        ):
                            turn.publish_text(idx, 0, delta, replace=False)

                    step = await self._adapter.stream_step(
                        working_history,
                        instructions=INSTRUCTIONS,
                        tools=self.tools,
                        on_text=on_text,
                    )
                    if turn.cancel_requested:
                        session.finish(turn, "cancelled")
                        return

                    working_history.append(step.assistant_record)
                    if not step.tool_calls:
                        session.history = trim_history(
                            working_history, MAX_HISTORY_MESSAGES
                        )
                        session.finish(turn, "completed")
                        return

                    if len(turn.tool_calls) + len(step.tool_calls) > MAX_TOOLS:
                        raise BridgeError(
                            "TOOL_LIMIT", "The turn exceeded its local tool limit."
                        )

                    for action in step.tool_calls:
                        if turn.cancel_requested:
                            session.finish(turn, "cancelled")
                            return
                        call = await self._run_tool(turn, action)
                        key = (f"step_{step_index}", call.tool_id)
                        turn.tool_calls[key] = call
                        outcome = call.outcome
                        payload = (
                            outcome.model_data
                            if outcome.status == "ok"
                            else {"code": outcome.error["code"]}
                        )
                        working_history.append(
                            {
                                "role": "tool",
                                "call_id": call.call_id,
                                "upstream_id": getattr(action, "upstream_id", None),
                                "name": call.tool,
                                "content": encode_json(payload),
                            }
                        )

                raise BridgeError(
                    "TOOL_LIMIT", "The turn exceeded its maximum reasoning steps."
                )
        except asyncio.CancelledError:
            if turn.status not in TERMINAL_STATES:
                session.finish(turn, "cancelled")
            return
        except Exception as exc:
            if turn.status in TERMINAL_STATES:
                return
            error = upstream_error(exc)
            raw_status = getattr(exc, "status_code", None)
            if raw_status is None:
                raw_status = getattr(exc, "code", None)
            http_status = (
                raw_status
                if isinstance(raw_status, int) and not isinstance(raw_status, bool)
                else None
            )
            logger.warning(
                "Agent turn failed provider=%s request=%s code=%s exc=%s status=%s",
                session.provider,
                str(turn.request_id)[:8],
                error.code,
                type(exc).__name__,
                http_status,
            )
            if not turn.events or turn.events[-1][0] != "error":
                turn.emit("error", **error.details())
            session.finish(turn, "failed")


AgentBridge = LocalAgentRuntime
