"""Translate the managed session stream into local text and whitelisted calls."""

import asyncio
from collections.abc import Iterable
from uuid import UUID, uuid4

from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
)

from agent.instructions import INSTRUCTIONS, INSTRUCTIONS_VERSION
from agent.simulation import SIMULATION_TOOL
from agent.tools import LocalTool, ToolCall, execute_bounded, tool_failure
from agent.turn import BridgeError, ManagedSession, ManagedTurn, TERMINAL_STATES
from agent.workbench_context import WorkbenchContext

MAX_TOOLS = 8
TOOL_TIMEOUT = 15
TURN_TIMEOUT = 90

_TURN_FINISHED = {f"agent.session.turn.{status}": status for status in TERMINAL_STATES}
_TEXT_DELTA = "agent.session.turn.output_text.delta"
_TEXT_DONE = "agent.session.turn.output_text.done"


def upstream_error(error: Exception) -> BridgeError:
    if isinstance(error, BridgeError):
        return error
    if isinstance(error, (APITimeoutError, TimeoutError)):
        return BridgeError(
            "UPSTREAM_TIMEOUT", "The assistant timed out.", retryable=True
        )
    if isinstance(error, (AuthenticationError, PermissionDeniedError)):
        return BridgeError(
            "UPSTREAM_AUTH", "The managed project did not authorize the assistant."
        )
    if isinstance(error, RateLimitError):
        return BridgeError(
            "UPSTREAM_LIMIT", "The managed project limit was reached.", retryable=True
        )
    return BridgeError(
        "UPSTREAM_ERROR",
        "The managed assistant could not confirm the request.",
        retryable=isinstance(error, APIConnectionError),
    )


class AgentBridge:
    def __init__(
        self, client, model: str, tools: Iterable[LocalTool] = (SIMULATION_TOOL,)
    ):
        self._sessions = client.beta.agents.sessions
        self._model = model
        self._tools = {tool.name: tool for tool in tools}
        self._worker_slots = asyncio.Semaphore(2)

    async def open_session(self) -> ManagedSession:
        try:
            session = await self._sessions.create(
                environment={"type": "none"},
                agent={
                    "model": self._model,
                    "name": "Quant Compass",
                    "instructions": INSTRUCTIONS,
                    "tools": [tool.definition() for tool in self._tools.values()],
                },
                metadata={"instructions_version": INSTRUCTIONS_VERSION},
                stream=False,
            )
            return ManagedSession(remote_id=session.id)
        except Exception as exc:
            raise upstream_error(exc) from exc

    def start(
        self,
        session: ManagedSession,
        request_id: UUID,
        context: WorkbenchContext,
        message: str,
    ) -> ManagedTurn:
        turn = session.reserve(request_id, context)
        turn.task = asyncio.create_task(self._drive(session, turn, message))
        return turn

    async def _drive(
        self, session: ManagedSession, turn: ManagedTurn, message: str
    ) -> None:
        try:
            async with asyncio.timeout(TURN_TIMEOUT):
                async with session.control:
                    page = await self._sessions.turns.list(
                        session.remote_id, order="desc", limit=32
                    )
                    turn.previous_roots = {
                        item.id for item in page.data if item.subagent_id is None
                    }
                    stream = await self._sessions.events.stream(session.remote_id)
                async with stream:
                    await self._send_message(session, turn, message)
                    async for event in stream:
                        await self._handle_event(session, turn, event)
                        if turn.status in TERMINAL_STATES:
                            break
                if turn.status not in TERMINAL_STATES:
                    await self._check_terminal(session, turn)
                if turn.status not in TERMINAL_STATES:
                    raise BridgeError(
                        "UPSTREAM_ERROR",
                        "The active turn could not be confirmed.",
                        retryable=True,
                    )
        except Exception as exc:
            if turn.status not in TERMINAL_STATES:
                turn.emit("error", **upstream_error(exc).details())
                session.finish(turn, "unconfirmed" if turn.submitted else "failed")

    async def _send_message(
        self, session: ManagedSession, turn: ManagedTurn, message: str
    ) -> None:
        context = turn.context
        context_line = (
            f"Workbench language: {context.language}; stage: {context.stage}; "
            f"plan: {context.plan.status}."
        )
        async with session.control:
            turn.submitted = True
            turn.status = "running"
            await self._sessions.events.create(
                session.remote_id,
                idempotency_key=str(turn.request_id),
                events=[
                    {
                        "type": "agent.session.input.message",
                        "input": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "input_text", "text": context_line},
                                    {"type": "input_text", "text": message},
                                ],
                            }
                        ],
                    }
                ],
            )

    async def _handle_event(self, session: ManagedSession, turn: ManagedTurn, event):
        kind = event.type
        if kind == "agent.session.requires_action":
            if event.session.id == session.remote_id:
                if turn.upstream_id is None:
                    await self._bind_root(session, turn)
                await self._handle_actions(
                    session, turn, event.session.required_actions
                )
            return
        if getattr(event, "session_id", None) != session.remote_id:
            return
        upstream_id = getattr(event, "turn_id", None)
        if (
            kind == "agent.session.turn.created"
            and turn.upstream_id is None
            and upstream_id not in turn.previous_roots
            and event.turn.subagent_id is None
            and upstream_id == event.turn.id
        ):
            turn.upstream_id = upstream_id
        if upstream_id is None or upstream_id != turn.upstream_id:
            return
        if (
            kind in _TURN_FINISHED
            and event.turn.id == upstream_id
            and event.turn.status == _TURN_FINISHED[kind]
        ):
            self._set_terminal(session, turn, event.turn.status)
        elif kind in {_TEXT_DELTA, _TEXT_DONE}:
            replace = kind == _TEXT_DONE
            turn.publish_text(
                event.output_index,
                event.content_index,
                event.text if replace else event.delta,
                replace=replace,
            )

    async def _bind_root(self, session: ManagedSession, turn: ManagedTurn) -> None:
        page = await self._sessions.turns.list(
            session.remote_id, order="desc", limit=32
        )
        roots = [
            item.id
            for item in page.data
            if item.session_id == session.remote_id
            and item.subagent_id is None
            and item.id not in turn.previous_roots
        ]
        if len(roots) == 1:
            turn.upstream_id = roots[0]

    async def _check_terminal(self, session: ManagedSession, turn: ManagedTurn) -> None:
        if turn.upstream_id is None:
            await self._bind_root(session, turn)
        if turn.upstream_id is not None:
            saved = await self._sessions.turns.retrieve(
                turn.upstream_id, session_id=session.remote_id
            )
            if saved.id == turn.upstream_id and saved.session_id == session.remote_id:
                self._set_terminal(session, turn, saved.status)

    @staticmethod
    def _set_terminal(session: ManagedSession, turn: ManagedTurn, status: str) -> None:
        if status not in TERMINAL_STATES or turn.status in TERMINAL_STATES:
            return
        if status == "failed":
            turn.emit(
                "error",
                **BridgeError(
                    "UPSTREAM_ERROR", "The managed assistant reported a failed turn."
                ).details(),
            )
        session.finish(turn, status)

    async def _handle_actions(
        self, session: ManagedSession, turn: ManagedTurn, actions, *, reconcile=False
    ):
        for action in actions:
            if action.type != "function_call" or action.turn_id != turn.upstream_id:
                continue
            key = action.turn_id, action.call_id
            call = turn.tool_calls.get(key)
            if call is None:
                if len(turn.tool_calls) >= MAX_TOOLS:
                    raise BridgeError(
                        "TOOL_LIMIT", "The turn exceeded its local tool limit."
                    )
                call = await self._run_tool(turn, action)
                turn.tool_calls[key] = call
            elif key in turn.delivered_tools and not reconcile:
                continue
            async with session.control:
                await self._sessions.events.create(
                    session.remote_id,
                    events=[call.upstream_event()],
                    idempotency_key=call.tool_id,
                )
                turn.delivered_tools.add(key)

    async def _run_tool(self, turn: ManagedTurn, action) -> ToolCall:
        tool = self._tools.get(action.name)
        if tool is None:
            return ToolCall.from_action(
                action, tool_failure("TOOL_NOT_ALLOWED", "This tool is unavailable.")
            )
        identifier = uuid4().hex
        turn.emit("tool_start", tool=tool.name, tool_id=identifier)
        try:
            async with asyncio.timeout(TOOL_TIMEOUT):
                await self._worker_slots.acquire()
                worker = asyncio.create_task(
                    asyncio.to_thread(
                        execute_bounded, tool, turn.context, action.arguments
                    )
                )
                worker.add_done_callback(lambda _: self._worker_slots.release())
                outcome = await asyncio.shield(worker)
        except TimeoutError:
            outcome = tool_failure(
                "TOOL_TIMEOUT", "The local tool timed out.", retryable=True
            )
        call = ToolCall.from_action(action, outcome, tool_id=identifier)
        turn.emit("tool_result", **call.browser_card())
        return call
