"""Single-process owner binding and local event delivery."""

import asyncio
import hashlib
import hmac
import secrets
from time import monotonic
from urllib.parse import urlparse

import httpx

from agent.bridge import LocalAgentRuntime
from agent.config import AgentConfig
from agent.model_adapters import (
    GEMINI_HOST,
    GeminiGenerateAdapter,
    OpenAIChatAdapter,
)
from agent.turn import BridgeError, ManagedSession, TERMINAL_STATES
from agent.tools import encode_json


class AgentService:
    def __init__(self):
        self.signing_key = secrets.token_bytes(32)
        self.by_owner = {}
        self.bridge = None
        self.gemini_bridge = None
        self._owned = []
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

    def get_bridge(self, provider="openai"):
        bridge = self.bridge if provider == "openai" else self.gemini_bridge
        if bridge is None:
            config = AgentConfig.from_environment(provider)
            if not config.configured:
                raise BridgeError(
                    "AGENT_UNAVAILABLE", "Configure the selected provider first."
                )
            if provider == "openai":
                bridge = self.bridge = LocalAgentRuntime(
                    OpenAIChatAdapter.from_config(config),
                    worker_slots=self.worker_slots,
                )
            else:
                bridge = self.gemini_bridge = LocalAgentRuntime(
                    GeminiGenerateAdapter.from_config(config),
                    worker_slots=self.worker_slots,
                )
            self._owned.append(bridge)
        return bridge

    async def close(self):
        tasks = [
            t.task
            for s in self.by_owner.values()
            for t in s.turns.values()
            if t.task and not t.task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for bridge in self._owned:
            await bridge.close()
        self._owned.clear()
        self.bridge = self.gemini_bridge = None
        self.by_owner.clear()
        self._requests.clear()

    def ensure_idle(self):
        if any(
            s.active or s.deleting or s.delete_attempted for s in self.by_owner.values()
        ):
            raise BridgeError(
                "TURN_ACTIVE",
                "Finish active or pending turns before updating settings.",
            )

    async def reset_bridges(self):
        self.ensure_idle()
        for bridge in self._owned:
            await bridge.close()
        self._owned.clear()
        self.bridge = self.gemini_bridge = None

    async def test_connection(self, provider: str, *, transport=None) -> dict:
        config = AgentConfig.from_environment(provider)
        if not config.configured:
            return dict(
                ok=False,
                provider=provider,
                model=config.model,
                latency_ms=None,
                detail="not_configured",
            )
        started = monotonic()
        if provider == "gemini":
            base = (config.base_url or GEMINI_HOST).rstrip("/")
            url = f"{base}/v1beta/models/{config.model}"
            headers = {"x-goog-api-key": config.api_key}
        else:
            base = (config.base_url or "https://api.openai.com/v1").rstrip("/")
            if config.base_url and urlparse(base).path in {"", "/"}:
                base += "/v1"
            url = f"{base}/models/{config.model}"
            headers = {"Authorization": f"Bearer {config.api_key}"}
        try:
            async with httpx.AsyncClient(
                trust_env=config.use_system_proxy,
                timeout=15.0,
                transport=transport,
            ) as client:
                response = await client.get(url, headers=headers)
        except httpx.TimeoutException:
            return dict(
                ok=False,
                provider=provider,
                model=config.model,
                latency_ms=int((monotonic() - started) * 1000),
                detail="timeout",
            )
        except httpx.HTTPError as exc:
            return dict(
                ok=False,
                provider=provider,
                model=config.model,
                latency_ms=int((monotonic() - started) * 1000),
                detail=type(exc).__name__,
            )
        latency_ms = int((monotonic() - started) * 1000)
        if response.status_code == 200:
            return dict(
                ok=True,
                provider=provider,
                model=config.model,
                latency_ms=latency_ms,
                detail="ok",
            )
        if response.status_code in {401, 403}:
            detail = "auth_failed"
        elif response.status_code == 404:
            detail = "model_not_found"
        else:
            detail = f"http_{response.status_code}"
        return dict(
            ok=False,
            provider=provider,
            model=config.model,
            latency_ms=latency_ms,
            detail=detail,
        )

    def session(self, owner, session_id):
        for provider in ("openai", "gemini"):
            session = self.by_owner.get((owner, provider))
            if session and session.session_id == session_id:
                return session
        raise BridgeError("SESSION_NOT_FOUND", "This workspace session is unavailable.")

    def forget(self, owner, session):
        del self.by_owner[owner, session.provider]
        # Keep duplicate-request protection without a pointer to the deleted session.
        for request_id in session.turns:
            self._requests[owner, request_id] = (session.provider, None)

    def send(self, owner, payload):
        if owner is None:
            raise BridgeError(
                "ORIGIN_FORBIDDEN", "Initialize the local workbench session first."
            )
        provider = payload.provider
        slot = (owner, provider)
        session = self.by_owner.get(slot)
        if payload.session_id is not None:
            bound = self.session(owner, payload.session_id)
            if bound.provider != provider:
                raise BridgeError(
                    "PROVIDER_MISMATCH", "Select the provider bound to this session."
                )
        previous = self._requests.get((owner, payload.request_id))
        if previous:
            if previous[0] != provider:
                raise BridgeError(
                    "PROVIDER_MISMATCH", "This request belongs to the other provider."
                )
            error = BridgeError(
                "DUPLICATE_REQUEST", "Recover the existing workspace conversation."
            )
            error.session_id = previous[1]
            raise error
        other = self.by_owner.get(
            (owner, "openai" if provider == "gemini" else "gemini")
        )
        if other and (other.active or other.deleting or other.delete_attempted):
            raise BridgeError(
                "TURN_ACTIVE", "Finish the operation with the other provider first."
            )
        if session and payload.session_id is None:
            error = BridgeError(
                "TURN_ACTIVE", "Recover the existing workspace conversation."
            )
            error.session_id = session.session_id
            raise error
        bridge = self.get_bridge(provider)
        if session is None:
            session = ManagedSession(provider=provider)
        turn = bridge.start(
            session, payload.request_id, payload.workbench_context, payload.message
        )
        self.by_owner[slot] = session
        self._requests[(owner, payload.request_id)] = (provider, session.session_id)
        return session, turn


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
