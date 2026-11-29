"""Single-process owner binding and local event delivery."""

import asyncio
import hashlib
import hmac
import secrets

from agent.bridge import AgentBridge
from agent.config import AgentConfig
from agent.turn import BridgeError, ManagedSession, TERMINAL_STATES
from agent.tools import encode_json


class AgentService:
    def __init__(self):
        self.signing_key = secrets.token_bytes(32)
        self.by_owner = {}
        self.bridge = None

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

    def get_bridge(self):
        if self.bridge is None:
            config = AgentConfig.from_environment()
            if not config.configured:
                raise BridgeError(
                    "AGENT_UNAVAILABLE", "Configure the workbench assistant first."
                )
            self.bridge = AgentBridge(config.client(), config.model)
        return self.bridge

    def session(self, owner, session_id):
        session = self.by_owner.get(owner)
        if session is None or session.session_id != session_id:
            raise BridgeError(
                "SESSION_NOT_FOUND", "This workspace session is unavailable."
            )
        return session

    def send(self, owner, payload):
        if owner is None:
            raise BridgeError(
                "ORIGIN_FORBIDDEN", "Initialize the local workbench session first."
            )
        if payload.session_id is not None:
            session = self.session(owner, payload.session_id)
        elif owner in self.by_owner:
            session = self.by_owner[owner]
            code = (
                "DUPLICATE_REQUEST"
                if payload.request_id in session.turns
                else "TURN_ACTIVE"
            )
            error = BridgeError(code, "Recover the existing workspace conversation.")
            error.session_id = session.session_id
            raise error
        else:
            self.get_bridge()
            session = ManagedSession(remote_id="")
            self.by_owner[owner] = session
        return session, self.get_bridge().start(
            session, payload.request_id, payload.workbench_context, payload.message
        )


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
