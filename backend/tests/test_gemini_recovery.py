"""Recover known interactions from authoritative snapshots at network boundaries."""

import asyncio
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from agent.config import AgentConfig
from agent.bridge import AgentBridge
from agent.registry import WORKBENCH_TOOLS
from agent.service import AgentService
from agent.tools import ToolOutcome
from agent.gemini_bridge import GeminiBridge
from agent.gemini_interactions import GeminiSession
from agent.turn import BridgeError, ManagedSession
from tests.agent_fixtures import common_recommendation as common_fixture
from tests.test_gemini_sdk_contract import interaction, stream
from tests.test_agent_session_and_routes import FakeManagedAPI


def test_two_clouds_share_slots_until_timed_out_threads_exit(
    common_recommendation, monkeypatch
):
    _, _, _, ctx, _ = common_recommendation
    release = Event()
    started = []

    def slow(context, args):
        started.append(args)
        release.wait(5)
        return ToolOutcome("ok", {}, {})

    tool = replace(WORKBENCH_TOOLS[0], execute=slow)
    monkeypatch.setattr("agent.bridge.TOOL_TIMEOUT", 0.25)

    async def exercise():
        slots = AgentService().worker_slots
        oa = AgentBridge(FakeManagedAPI().client, "fixture", [tool], worker_slots=slots)
        gm = GeminiBridge(
            AgentConfig("model", "fixture"),
            tools=[tool],
            worker_slots=slots,
            transport=httpx.MockTransport(lambda req: httpx.Response(500)),
        )
        try:

            async def run(bridge, i):
                turn = ManagedSession("").reserve(uuid4(), ctx)
                return await bridge.local_call(
                    turn,
                    SimpleNamespace(
                        name=tool.name, turn_id=str(i), call_id=str(i), arguments={}
                    ),
                )

            outcomes = await asyncio.gather(
                *(run(bridge, i) for i, bridge in enumerate((gm, oa, gm, oa)))
            )
            assert len(started) == 2
            assert all(c.outcome.error["code"] == "TOOL_TIMEOUT" for c in outcomes)
            assert (await run(oa, 4)).outcome.error["code"] == "TOOL_TIMEOUT" and len(
                started
            ) == 2
        finally:
            release.set()
            await gm.close()

    asyncio.run(exercise())


common_recommendation = common_fixture


@pytest.mark.parametrize("with_cursor", [True, False])
def test_interrupted_stream_recovers_only_model_output(
    common_recommendation, with_cursor
):
    _, _, _, context, _ = common_recommendation
    gets, readers, posts = [], [], []

    def handle(req):
        if req.method == "POST":
            posts.append(req.url.path)
            return httpx.Response(200, json=interaction("i", "in_progress"))
        if "stream" in req.url.params:
            readers.append(req.url.params.get("last_event_id"))
            if len(readers) == 1:
                return stream(
                    {
                        "event_type": "step.start",
                        "index": 0,
                        "step": {"type": "thought"},
                    },
                    {
                        "event_type": "step.delta",
                        "index": 0,
                        "delta": {"type": "text", "text": "SECRET"},
                    },
                    {
                        "event_type": "step.start",
                        "index": 1,
                        "step": {"type": "model_output"},
                    },
                    {
                        "event_type": "step.delta",
                        "index": 1,
                        "delta": {"type": "text", "text": "hello"},
                        **({"event_id": "cursor1"} if with_cursor else {}),
                    },
                )
            return stream(
                {
                    "event_type": "step.delta",
                    "index": 1,
                    "delta": {"type": "text", "text": " there"},
                },
                {"event_type": "interaction.status_update", "status": "completed"},
            )
        gets.append(req.url.path)
        stages = [
            {"type": "thought"},
            {
                "type": "model_output",
                "content": [{"type": "text", "text": "hello there"}],
            },
        ]
        return httpx.Response(
            200,
            json=interaction(
                "i",
                "completed" if len(readers) == 2 else "in_progress",
                stages if len(readers) == 2 else [],
            ),
        )

    async def exercise():
        bridge = GeminiBridge(
            AgentConfig("model", "fixture"), transport=httpx.MockTransport(handle)
        )
        session = GeminiSession("")
        try:
            turn = bridge.start(session, uuid4(), context, "fixture")
            await turn.task
            assert turn.status == "unconfirmed" and session.active is turn
            assert bridge.recover(session, turn.request_id) is turn
            await turn.task
            assert len(posts) == 1 and readers == [
                None,
                "cursor1" if with_cursor else None,
            ]
            assert turn.status == "completed" and session.remote_id == "i"
            assert [v[1] for v in turn.parts.values()] == ["hello there"]
            assert "SECRET" not in repr(turn.events)
        finally:
            await bridge.close()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "problem", ["conflicting_call", "missing_id", "wrong_parent", "nine_tools"]
)
def test_invalid_batch_never_executes_or_creates_continuation(
    common_recommendation, problem
):
    _, _, _, ctx, _ = common_recommendation
    posts = []

    def handle(req):
        if req.method == "POST":
            posts.append(req.url.path)
            return httpx.Response(
                200,
                json=interaction(
                    "i",
                    "cancelled" if req.url.path.endswith("cancel") else "in_progress",
                ),
            )
        call = {
            "type": "function_call",
            "id": "f",
            "name": "get_workbench_snapshot",
            "arguments": {},
        }
        calls = [call]
        if problem == "conflicting_call":
            calls.append({**call, "arguments": {"section": "assets"}})
        if problem == "missing_id":
            calls.append({**call, "id": ""})
        if problem == "nine_tools":
            calls = [{**call, "id": str(i)} for i in range(9)]
        return httpx.Response(
            200,
            json=interaction(
                "i",
                "requires_action",
                calls,
                parent="wrong" if problem == "wrong_parent" else None,
            ),
        )

    async def exercise():
        bridge = GeminiBridge(
            AgentConfig("model", "fixture"), transport=httpx.MockTransport(handle)
        )
        session = GeminiSession("")
        try:
            turn = bridge.start(session, uuid4(), ctx, "fixture")
            await turn.task
            assert turn.status == "unconfirmed" and not turn.tool_calls
            assert [p for p in posts if not p.endswith("/cancel")] == [
                "/v1beta/interactions"
            ]
        finally:
            await bridge.close()

    asyncio.run(exercise())


def test_provider_send_is_atomic_across_slots(common_recommendation, monkeypatch):
    from agent.service import AgentService
    from api.agent_models import SendMessage

    _, _, _, ctx, _ = common_recommendation
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def exercise():
        service = AgentService()
        gate = asyncio.Event()

        async def handle(req):
            await gate.wait()
            return httpx.Response(200, json=interaction("i", "completed"))

        service.gemini_bridge = GeminiBridge(
            AgentConfig("model", "fixture"),
            transport=httpx.MockTransport(handle),
            worker_slots=service.worker_slots,
        )
        msg = SendMessage(
            mode="send",
            provider="gemini",
            session_id=None,
            request_id=uuid4(),
            cloud_consent=True,
            message="fixture",
            workbench_context=ctx,
        )
        try:
            old = msg.model_copy(update={"provider": "openai"})
            with pytest.raises(BridgeError) as unconfigured:
                service.send("workspace", old)
            assert unconfigured.value.code == "AGENT_UNAVAILABLE"
            session, turn = service.send("workspace", msg)
            with pytest.raises(BridgeError) as duplicate:
                service.send("workspace", old)
            assert duplicate.value.code == "PROVIDER_MISMATCH"
            with pytest.raises(BridgeError) as busy:
                service.send(
                    "workspace", old.model_copy(update={"request_id": uuid4()})
                )
            assert busy.value.code == "TURN_ACTIVE"
            gate.set()
            await turn.task
            assert turn.status == "completed"
            assert (
                await service.gemini_bridge.cancel(session, turn.request_id)
            ) == "completed"
        finally:
            await service.gemini_bridge.close()

    asyncio.run(exercise())
