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
from agent.registry import WORKBENCH_TOOLS
from agent.lifecycle import SessionLifecycle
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


class ToolBridge:
    def __init__(self, model, tools, worker_slots=None):
        self._model = model
        self._tools = {tool.name: tool for tool in tools}
        self._worker_slots = worker_slots or asyncio.Semaphore(2)

    async def local_call(self, turn, action):
        key = action.turn_id, action.call_id
        if key not in turn.tool_calls:
            if len(turn.tool_calls) >= MAX_TOOLS:
                raise BridgeError(
                    "TOOL_LIMIT", "The turn exceeded its local tool limit."
                )
            if key not in turn.pending_tools:
                turn.pending_tools[key] = asyncio.create_task(
                    self._run_tool(turn, action)
                )
            turn.tool_calls[key] = await asyncio.shield(turn.pending_tools[key])
            del turn.pending_tools[key]
        return turn.tool_calls[key]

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
                if turn.cancel_requested or turn.status in TERMINAL_STATES:
                    self._worker_slots.release()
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
                outcome = await asyncio.shield(worker)
        except TimeoutError:
            outcome = tool_failure(
                "TOOL_TIMEOUT", "The local tool timed out.", retryable=True
            )
        call = ToolCall.from_action(action, outcome, tool_id=identifier)
        if not turn.cancel_requested and turn.status not in TERMINAL_STATES:
            turn.emit("tool_result", **call.browser_card())
        return call


class AgentBridge(ToolBridge, SessionLifecycle):
    def __init__(
        self,
        client,
        model: str,
        tools: Iterable[LocalTool] = WORKBENCH_TOOLS,
        *,
        worker_slots=None,
    ):
        self._sessions = client.beta.agents.sessions
        super().__init__(model, tools, worker_slots)
        self._client = client

    async def close(self):
        await self._client.close()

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

    async def _drive(
        self, session: ManagedSession, turn: ManagedTurn, message: str
    ) -> None:
        try:
            async with asyncio.timeout_at(turn.deadline):
                if message is None:
                    await self._resume(session, turn)
                else:
                    await self._run_new(session, turn, message)
                    if turn.status not in TERMINAL_STATES:
                        await self._resume(session, turn)
                if turn.status not in TERMINAL_STATES:
                    raise BridgeError(
                        "UPSTREAM_ERROR",
                        "The active turn could not be confirmed.",
                        retryable=True,
                    )
        except asyncio.CancelledError:
            if turn.status in TERMINAL_STATES:
                return
            raise
        except Exception as exc:
            if turn.status in TERMINAL_STATES:
                return
            error = upstream_error(exc)
            if not turn.upstream_id and isinstance(
                exc, (AuthenticationError, PermissionDeniedError, RateLimitError)
            ):
                turn.submitted = False
            try:
                if turn.submitted and (
                    error.code in {"TOOL_LIMIT", "RESULT_TOO_LARGE"}
                    or asyncio.get_running_loop().time() >= turn.deadline
                    or turn.cancel_requested
                ):
                    turn.emit("error", **error.details())
                    turn.cancel_requested = True
                    await self.cancel(session, turn.request_id)
                elif turn.submitted and message is not None:
                    async with asyncio.timeout_at(turn.deadline):
                        await self._resume(session, turn)
            except Exception:
                pass
            if turn.status not in TERMINAL_STATES:
                if not turn.events or turn.events[-1][0] != "error":
                    turn.emit("error", **error.details())
                session.finish(turn, "unconfirmed" if turn.submitted else "failed")

    async def _run_new(self, session, turn, message):
        async with session.control:
            if not session.remote_id:
                session.creation_uncertain = True
                try:
                    remote = await self.open_session()
                except BridgeError as exc:
                    if exc.code in {"UPSTREAM_AUTH", "UPSTREAM_LIMIT"}:
                        session.creation_uncertain = False
                    raise
                session.remote_id = remote.remote_id
                session.creation_uncertain = False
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
                if turn.status in TERMINAL_STATES:
                    break
                await self._handle_event(session, turn, event)
                if turn.status in TERMINAL_STATES:
                    break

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
                if turn.cancel_requested:
                    await self._cancel_known(session, turn)
                    return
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
            if turn.cancel_requested:
                await self._cancel_known(session, turn)
        if upstream_id is None or upstream_id != turn.upstream_id:
            return
        if (
            kind in _TURN_FINISHED
            and event.turn.id == upstream_id
            and event.turn.status == _TURN_FINISHED[kind]
        ):
            if event.turn.status == "completed" and (turn.resumed or not turn.parts):
                await self._restore_items(session, turn)
            self._set_terminal(session, turn, event.turn.status)
        elif kind in {_TEXT_DELTA, _TEXT_DONE}:
            if getattr(event, "item_id", None):
                turn.item_indices[event.item_id] = event.output_index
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
        if (
            turn.task
            and turn.task is not asyncio.current_task()
            and not turn.task.done()
        ):
            turn.task.cancel()

    async def _handle_actions(
        self, session: ManagedSession, turn: ManagedTurn, actions, *, reconcile=False
    ):
        for action in actions:
            if action.type != "function_call" or action.turn_id != turn.upstream_id:
                continue
            if turn.cancel_requested or turn.status in TERMINAL_STATES:
                return
            key = action.turn_id, action.call_id
            if key in turn.delivered_tools and not reconcile:
                continue
            call = await self.local_call(turn, action)
            async with session.control:
                if turn.cancel_requested or session.active is not turn:
                    return
                await self._sessions.events.create(
                    session.remote_id,
                    events=[call.upstream_event()],
                    idempotency_key=call.tool_id,
                )
                turn.delivered_tools.add(key)
