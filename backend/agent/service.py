"""Single-process owner binding and local event delivery."""

import asyncio
import hashlib
import hmac
import secrets
from agent.model_catalog import ModelCatalog
from agent.codex_login import BrowserLogin
from agent.codex_client import CodexClient, status
from agent.turn import BridgeError, ManagedSession, TERMINAL_STATES
from agent.tools import encode_json


class AgentService:
    def __init__(self):
        self.catalog = ModelCatalog()
        self.login = BrowserLogin()
        self.signing_key = secrets.token_bytes(32)
        self.by_owner = {}
        self._requests = {}
        self.worker_slots = asyncio.Semaphore(2)
        self.lifespan_users = 0

    def issue_owner(self):
        nonce = secrets.token_urlsafe(32)
        return nonce + "." + self._signature(nonce)

    def _signature(self, nonce):
        return hmac.new(self.signing_key, nonce.encode(), hashlib.sha256).hexdigest()

    def owner(self, token):
        if not token or not token.isascii() or len(token) > 150:
            return None
        nonce, _, signature = token.partition(".")
        return (
            nonce
            if nonce and hmac.compare_digest(self._signature(nonce), signature)
            else None
        )

    def session(self, owner, session_id):
        session = self.by_owner.get(owner)
        if session and session.session_id == session_id:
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
            error = BridgeError("DUPLICATE_REQUEST", "Recover the existing turn.")
            error.session_id = self._requests[key]
            raise error
        if payload.session_id:
            session = self.session(owner, payload.session_id)
        elif owner in self.by_owner:
            error = BridgeError("TURN_ACTIVE", "Recover the existing session.")
            error.session_id = self.by_owner[owner].session_id
            raise error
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
        self._requests[key] = session.session_id
        self.by_owner[owner] = session
        turn.task = asyncio.create_task(
            self.drive(owner, session, turn, payload.message)
        )
        return session, turn

    async def drive(self, owner, session, turn, message):
        state = "failed"
        turn.status = "running"
        try:
            async with asyncio.timeout_at(turn.deadline):
                if session.client is None:
                    session.client = CodexClient(self.worker_slots)
                await session.client.run(turn, message)
                state = "completed"
        except asyncio.CancelledError:
            state = "cancelled"
        except Exception as exc:
            code = (
                "UPSTREAM_TIMEOUT"
                if isinstance(exc, TimeoutError)
                else "UPSTREAM_ERROR"
            )
            error = (
                exc
                if isinstance(exc, BridgeError)
                else BridgeError(code, "Codex unavailable.")
            )
            turn.emit("error", **error.details())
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
        turn = session.turns.get(request_id)
        if not turn:
            raise BridgeError("TURN_NOT_FOUND", "Unknown turn.")
        return turn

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
        for request_id in session.turns:
            self._requests[owner, request_id] = None

    async def close(self):
        await self.login.close()
        for owner, session in list(self.by_owner.items()):
            if session.active:
                await self.cancel(session, session.active.request_id)
            await self.delete(owner, session)
        self._requests.clear()


async def event_stream(session, turn, mode):
    sequence = 0

    def pack(name, data):
        nonlocal sequence
        sequence += 1
        payload = {
            "v": 1,
            "session_id": str(session.session_id),
            "request_id": str(turn.request_id),
            "seq": sequence,
            **data,
        }
        return f"event: {name}\ndata: {encode_json(payload)}\n\n"

    context = turn.context
    cursor = 0
    initial = []
    if mode == "recover":
        cursor = len(turn.events)
        latest = next((e for e in reversed(turn.events) if e[0] == "codex"), None)
        if latest:
            initial.append(latest)
        initial.extend(
            ("tool_result", call.browser_card())
            for call in turn.tool_calls.values()
            if call.tool
            in {event["tool"] for name, event in turn.events if name == "tool_start"}
        )
        initial.extend(
            (
                "text_delta",
                {
                    "part_id": part_id,
                    "output_index": output,
                    "content_index": content,
                    "op": "replace",
                    "text": text,
                },
            )
            for (output, content), (part_id, text) in sorted(turn.parts.items())
        )
        if turn.status in TERMINAL_STATES or turn.status == "unconfirmed":
            initial.extend(
                (name, data) for name, data in turn.events[-2:] if name == "error"
            )
            initial.append(("done", {"status": turn.status}))
    yield pack(
        "session",
        {
            "mode": mode,
            "provider": session.provider,
            "stage": context.stage,
            "plan_status": context.plan.status,
            "decision_hash": context.plan.decision_hash,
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
        signal = turn.changed
        try:
            await asyncio.wait_for(signal.wait(), 15)
        except TimeoutError:
            yield ": heartbeat\n\n"
