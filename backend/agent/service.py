"""Single-process owner binding, turn/session state, and SSE v1 event delivery."""

import asyncio
from dataclasses import dataclass, field
import hashlib
import hmac
import secrets
from typing import Any
from uuid import UUID, uuid4

from agent.codex_client import BrowserLogin, CodexClient, ModelCatalog, status
from agent.tools import ToolCall, encode_json
from agent.workbench_context import BridgeError, WorkbenchContext

TERMINAL_STATES = frozenset({"completed", "cancelled", "failed"})
MAX_TEXT_BYTES = 32 * 1024


@dataclass
class ManagedTurn:
    request_id: UUID
    context: WorkbenchContext
    model: str | None = None
    effort: str | None = None
    deadline: float = 0.0
    cancel_requested: bool = False
    status: str = "starting"
    tool_calls: dict[tuple[str, str], ToolCall] = field(default_factory=dict)
    parts: dict[tuple[int, int], tuple[str, str]] = field(default_factory=dict)
    events: list[tuple[str, dict]] = field(default_factory=list, repr=False)
    changed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)

    def emit(self, name: str, **data) -> None:
        self.events.append((name, data))
        self.changed.set()
        self.changed = asyncio.Event()

    def publish_text(
        self, output_index: int, content_index: int, text: str, *, replace: bool
    ):
        if min(output_index, content_index) < 0:
            raise BridgeError("UPSTREAM_ERROR", "Invalid assistant text coordinates.")
        index = (output_index, content_index)
        part_id, previous = self.parts.get(index, ("", ""))
        updated = text if replace else previous + text
        if updated == previous:
            return
        total = sum(len(v.encode("utf-8")) for _, v in self.parts.values())
        if (
            total - len(previous.encode("utf-8")) + len(updated.encode("utf-8"))
            > MAX_TEXT_BYTES
        ):
            raise BridgeError(
                "RESULT_TOO_LARGE", "The assistant reply exceeds its size limit."
            )
        part_id = part_id or uuid4().hex
        self.parts[index] = (part_id, updated)
        self.emit(
            "text_delta",
            part_id=part_id,
            output_index=output_index,
            content_index=content_index,
            op="replace" if replace else "append",
            text=text,
        )


@dataclass
class ManagedSession:
    provider: str = "codex"
    client: Any = field(default=None, repr=False)
    idle_timer: Any = field(default=None, repr=False)
    deleting: bool = False
    session_id: UUID = field(default_factory=uuid4)
    active: ManagedTurn | None = field(default=None, repr=False)
    turns: dict[UUID, ManagedTurn] = field(default_factory=dict, repr=False)

    def reserve(self, request_id: UUID, context: WorkbenchContext) -> ManagedTurn:
        if self.deleting:
            raise BridgeError("TURN_ACTIVE", "Finish clearing this session first.")
        if request_id in self.turns:
            raise BridgeError(
                "DUPLICATE_REQUEST", "Recover the existing submitted turn."
            )
        if self.active is not None:
            raise BridgeError("TURN_ACTIVE", "The previous turn is still active.")
        turn = ManagedTurn(request_id, context.model_copy(deep=True))
        turn.deadline = asyncio.get_running_loop().time() + 240
        self.turns[request_id] = turn
        self.active = turn
        return turn

    def finish(self, turn: ManagedTurn, status: str) -> None:
        turn.status = status
        if self.active is turn and status in TERMINAL_STATES:
            self.active = None
        turn.emit("done", status=status)


class AgentService:
    def __init__(self):
        self.catalog, self.login = ModelCatalog(), BrowserLogin()
        self.signing_key = secrets.token_bytes(32)
        self.by_owner, self._requests = {}, {}
        self.worker_slots, self.lifespan_users = asyncio.Semaphore(2), 0

    def _signature(self, nonce):
        return hmac.new(self.signing_key, nonce.encode(), hashlib.sha256).hexdigest()

    def issue_owner(self):
        nonce = secrets.token_urlsafe(32)
        return nonce + "." + self._signature(nonce)

    def owner(self, token):
        if not token or not token.isascii() or len(token) > 150:
            return None
        nonce, _, sig = token.partition(".")
        return (
            nonce
            if nonce and hmac.compare_digest(self._signature(nonce), sig)
            else None
        )

    def session(self, owner, session_id):
        if (session := self.by_owner.get(owner)) and session.session_id == session_id:
            return session
        raise BridgeError("SESSION_NOT_FOUND", "This workspace session is unavailable.")

    def send(self, owner, payload):
        if owner is None:
            raise BridgeError(
                "ORIGIN_FORBIDDEN", "Initialize the local workbench session first."
            )
        if self.login.busy:
            raise BridgeError("TURN_ACTIVE", "Finish login first.")
        if not status()["configured"]:
            raise BridgeError("AGENT_UNAVAILABLE", "Sign in to Codex first.")
        key = owner, payload.request_id
        if key in self._requests:
            err = BridgeError("DUPLICATE_REQUEST", "Recover the existing turn.")
            err.session_id = self._requests[key]
            raise err
        if payload.session_id:
            session = self.session(owner, payload.session_id)
        elif owner in self.by_owner:
            err = BridgeError("TURN_ACTIVE", "Recover the existing session.")
            err.session_id = self.by_owner[owner].session_id
            raise err
        else:
            if len(self.by_owner) >= 4:
                raise BridgeError(
                    "CAPACITY_EXCEEDED", "Too many open workbench sessions."
                )
            session = ManagedSession()
        selection = self.catalog.resolve(payload.model, payload.effort)
        turn = session.reserve(payload.request_id, payload.workbench_context)
        turn.model, turn.effort = selection
        if session.idle_timer:
            session.idle_timer.cancel()
        self._requests[key], self.by_owner[owner] = session.session_id, session
        turn.task = asyncio.create_task(
            self.drive(owner, session, turn, payload.message)
        )
        return session, turn

    async def drive(self, owner, session, turn, message):
        state, turn.status = "failed", "running"
        try:
            async with asyncio.timeout_at(turn.deadline):
                if session.client is None:
                    session.client = CodexClient(self.worker_slots)
                await session.client.run(turn, message)
                state = "completed"
        except asyncio.CancelledError:
            state = "cancelled"
        except Exception as exc:
            err = (
                exc
                if isinstance(exc, BridgeError)
                else BridgeError(
                    "UPSTREAM_TIMEOUT"
                    if isinstance(exc, TimeoutError)
                    else "UPSTREAM_ERROR",
                    "Codex unavailable.",
                )
            )
            turn.emit("error", **err.details())
        finally:
            if state != "completed":
                await self.disconnect(session)
            session.finish(turn, state)
            self.expire_later(owner, session)

    def expire_later(self, owner, session):
        def expire():
            if self.by_owner.get(owner) is session and not session.active:
                asyncio.create_task(self.delete(owner, session))

        session.idle_timer = asyncio.get_running_loop().call_later(1800, expire)

    async def disconnect(self, session):
        if session.client:
            client, session.client = session.client, None
            await client.close()

    def recover(self, session, request_id):
        if turn := session.turns.get(request_id):
            return turn
        raise BridgeError("TURN_NOT_FOUND", "Unknown turn.")

    async def cancel(self, session, request_id):
        turn = session.turns.get(request_id)
        if not turn or (session.active and session.active is not turn):
            raise BridgeError("TURN_MISMATCH", "Unknown active turn.")
        if turn is session.active and not turn.cancel_requested:
            turn.cancel_requested = True
            turn.task.cancel()
            await asyncio.gather(turn.task, return_exceptions=True)
            if session.active is turn:
                session.finish(turn, "cancelled")
                self.expire_later(
                    next(k for k, v in self.by_owner.items() if v is session), session
                )
        return turn.status if turn.status in TERMINAL_STATES else "cancelling"

    async def delete(self, owner, session):
        if session.active or session.deleting:
            raise BridgeError("TURN_ACTIVE", "Finish the current turn first.")
        session.deleting = True
        if session.idle_timer:
            session.idle_timer.cancel()
        await self.disconnect(session)
        self.by_owner.pop(owner, None)
        for req_id in session.turns:
            self._requests[owner, req_id] = None

    async def close(self):
        await self.login.close()
        for owner, session in list(self.by_owner.items()):
            if session.active:
                await self.cancel(session, session.active.request_id)
            await self.delete(owner, session)
        self._requests.clear()


async def event_stream(session, turn, mode):
    sequence, cursor, initial = 0, 0, []

    def pack(name, data):
        nonlocal sequence
        sequence += 1
        return f"event: {name}\ndata: {encode_json({'v': 1, 'session_id': str(session.session_id), 'request_id': str(turn.request_id), 'seq': sequence, **data})}\n\n"

    if mode == "recover":
        cursor = len(turn.events)
        if latest := next((e for e in reversed(turn.events) if e[0] == "codex"), None):
            initial.append(latest)
        started = {ev["tool"] for n, ev in turn.events if n == "tool_start"}
        initial.extend(
            ("tool_result", c.browser_card())
            for c in turn.tool_calls.values()
            if c.tool in started
        )
        initial.extend(
            (
                "text_delta",
                {
                    "part_id": pid,
                    "output_index": out,
                    "content_index": cidx,
                    "op": "replace",
                    "text": txt,
                },
            )
            for (out, cidx), (pid, txt) in sorted(turn.parts.items())
        )
        if turn.status in TERMINAL_STATES or turn.status == "unconfirmed":
            initial.extend((n, d) for n, d in turn.events[-2:] if n == "error")
            initial.append(("done", {"status": turn.status}))
    yield pack(
        "session",
        {
            "mode": mode,
            "provider": session.provider,
            "stage": turn.context.stage,
            "plan_status": turn.context.plan.status,
            "decision_hash": turn.context.plan.decision_hash,
        },
    )
    for name, data in initial:
        yield pack(name, data)
        if name == "done":
            return
    while True:
        while cursor < len(turn.events):
            name, data = turn.events[cursor]
            cursor += 1
            yield pack(name, data)
            if name == "done":
                return
        try:
            await asyncio.wait_for(turn.changed.wait(), 15)
        except TimeoutError:
            yield ": heartbeat\n\n"
