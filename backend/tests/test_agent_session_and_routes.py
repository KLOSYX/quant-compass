"""Managed session lifecycle and production HTTP contracts with synthetic transport."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from agent.bridge import AgentBridge
from agent.simulation import SIMULATION_TOOL
from agent.turn import BridgeError
from tests import agent_fixtures
from tests.agent_fixtures import audit_tables

common_recommendation = agent_fixtures.common_recommendation


class FakeManagedAPI:
    def __init__(self):
        self.client = SimpleNamespace(
            beta=SimpleNamespace(agents=SimpleNamespace(sessions=self))
        )
        self.events = SimpleNamespace(stream=self.stream, create=self.submit)
        self.turns = SimpleNamespace(list=self.list, retrieve=self.retrieve)
        self.requests = []
        self.roots = []
        self.creation = []
        self.readers = 0

    async def create(self, **kwargs):
        self.creation.append(kwargs)
        return SimpleNamespace(id="remote_session")

    async def list(self, session_id, **kwargs):
        assert session_id == "remote_session"
        return SimpleNamespace(data=list(self.roots))

    async def retrieve(self, turn_id, *, session_id):
        return next(turn for turn in self.roots if turn.id == turn_id)

    async def stream(self, session_id):
        assert session_id == "remote_session"
        return FakeStream(self)

    async def submit(self, session_id, *, events, idempotency_key):
        assert session_id == "remote_session" and self.readers == 1
        self.requests.append((events[0], idempotency_key))
        if events[0]["type"] == "agent.session.input.message":
            self.roots.append(
                SimpleNamespace(
                    id=f"remote_turn_{len(self.roots)}",
                    session_id=session_id,
                    subagent_id=None,
                    status="waiting",
                )
            )


class FakeStream:
    def __init__(self, server):
        self.server = server

    async def __aenter__(self):
        self.server.readers += 1
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.server.readers -= 1

    async def __aiter__(self):
        turn = self.server.roots[-1]
        fields = {"session_id": turn.session_id, "turn_id": turn.id}
        yield SimpleNamespace(type="agent.session.turn.created", turn=turn, **fields)
        action = SimpleNamespace(
            type="function_call",
            turn_id=turn.id,
            call_id="call_id_shared_across_turns",
            name="simulate_what_if",
            arguments={"overrides": {"monthly_budget_delta": 2000}},
        )
        waiting = SimpleNamespace(
            type="agent.session.requires_action",
            session=SimpleNamespace(id=turn.session_id, required_actions=[action]),
        )
        yield waiting
        yield waiting
        yield SimpleNamespace(
            type="agent.session.turn.output_text.delta",
            output_index=0,
            content_index=0,
            delta="比",
            **fields,
        )
        yield SimpleNamespace(
            type="agent.session.turn.output_text.done",
            output_index=0,
            content_index=0,
            text="比较",
            **fields,
        )
        turn.status = "completed"
        yield SimpleNamespace(type="agent.session.turn.completed", turn=turn, **fields)


def test_bridge_returns_same_turn_tool_result_once_and_separates_followups(
    common_recommendation,
):
    path, _, _, context, _ = common_recommendation
    before = audit_tables(path)
    fake = FakeManagedAPI()
    execution = Mock(wraps=SIMULATION_TOOL.execute)
    tool = replace(SIMULATION_TOOL, execute=execution)

    async def exchange():
        bridge = AgentBridge(fake.client, "synthetic-workbench", [tool])
        session = await bridge.open_session()
        original = bridge.start(
            session, uuid4(), context, "Add 2000 to the monthly budget"
        )
        with pytest.raises(BridgeError) as locked:
            bridge.start(session, uuid4(), context, "An overlapping message")
        assert locked.value.code == "TURN_ACTIVE"
        await original.task
        assert original.status == "completed" and session.active is None
        with pytest.raises(BridgeError) as duplicate:
            bridge.start(session, original.request_id, context, "A duplicate")
        assert duplicate.value.code == "DUPLICATE_REQUEST"

        followup = bridge.start(session, uuid4(), context, "Repeat the simulation")
        await followup.task
        for turn in (original, followup):
            assert [name for name, _ in turn.events] == [
                "tool_start",
                "tool_result",
                "text_delta",
                "text_delta",
                "done",
            ]
            first, card, append, replacement, done = [data for _, data in turn.events]
            assert first["tool_id"] == card["tool_id"]
            assert card["status"] == "ok"
            assert card["data"]["scenario"]["cash"]["monthly_budget"] == 5000
            assert append["part_id"] == replacement["part_id"]
            assert (append["op"], replacement["op"]) == ("append", "replace")
            assert done == {"status": "completed"}
        return original, followup

    first, second = asyncio.run(exchange())
    assert execution.call_count == 2
    assert len(fake.creation) == 1
    registered = fake.creation[0]
    assert registered["environment"] == {"type": "none"}
    assert [tool["name"] for tool in registered["agent"]["tools"]] == [
        "simulate_what_if"
    ]
    assert len(fake.requests) == 4
    for index, turn in enumerate((first, second)):
        message, key = fake.requests[2 * index]
        assert key == str(turn.request_id)
        assert "8000" not in json.dumps(message)
        assert "decision_hash" not in json.dumps(message)
        response, tool_key = fake.requests[2 * index + 1]
        assert (response["turn_id"], response["call_id"]) == (
            f"remote_turn_{index}",
            "call_id_shared_across_turns",
        )
        assert tool_key == turn.events[0][1]["tool_id"]
        assert response["success"]
        assert json.loads(response["output"])["scenario"]["monthly_budget"] == 5000
    assert audit_tables(path) == before


def test_agent_http_boundaries_without_upstream(monkeypatch):
    from fastapi.testclient import TestClient
    from agent.service import AgentService
    from api import agent_routes
    from main import app

    service = AgentService()
    monkeypatch.setattr(agent_routes, "SERVICE", service)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    secret = "private-untrusted-value"
    with TestClient(app) as client:
        response = client.get("/api/agent/status")
        assert {
            key: response.json()[key]
            for key in ("enabled", "configured", "model", "retention")
        } == {
            "enabled": True,
            "configured": False,
            "model": agent_routes.provider_status()["model"],
            "retention": "openai_hosted_session",
        }
        cookie = response.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        for data, headers, code in [
            (b"{}", {"Origin": "https://invalid.example"}, "ORIGIN_FORBIDDEN"),
            (b"{}", {"content-type": "text/plain"}, "UNSUPPORTED_MEDIA_TYPE"),
            (b"{", {}, "BAD_REQUEST"),
            (b'{"a":1,"a":2}', {}, "BAD_REQUEST"),
            (b'{"message":"\xff"}', {}, "BAD_REQUEST"),
            (b"x" * 65537, {}, "BODY_TOO_LARGE"),
            (json.dumps({"mode": secret}).encode(), {}, "INVALID_INPUT"),
        ]:
            result = client.post(
                "/api/agent/chat",
                content=data,
                headers={"content-type": "application/json", **headers},
            )
            assert result.json()["error"]["code"] == code and secret not in result.text
        assert service.bridge is None and not service.by_owner


def test_agent_http_stream_recovery_owner_and_delete(
    common_recommendation, monkeypatch
):
    from fastapi.testclient import TestClient
    from unittest.mock import AsyncMock
    from agent.service import AgentService
    from api import agent_routes
    from main import app

    _, _, _, context, _ = common_recommendation
    fake = FakeManagedAPI()
    fake.delete = AsyncMock()
    service = AgentService()
    service.bridge = AgentBridge(fake.client, "synthetic")
    monkeypatch.setattr(agent_routes, "SERVICE", service)
    chat = "/api/agent/chat"
    request = {
        "mode": "send",
        "provider": "openai",
        "session_id": None,
        "request_id": str(uuid4()),
        "message": "Test",
        "workbench_context": context.model_dump(by_alias=True),
        "cloud_consent": True,
    }

    def events(response):
        assert response.status_code == 200 and response.headers[
            "content-type"
        ].startswith("text/event-stream")
        result = [
            (block.splitlines()[0][7:], json.loads(block.splitlines()[1][6:]))
            for block in response.text.strip().split("\n\n")
        ]
        assert [e["seq"] for _, e in result] == list(range(1, len(result) + 1))
        assert all(
            e["v"] == 1 and e["request_id"] == request["request_id"] for _, e in result
        )
        assert (
            result[0][0] == "session"
            and result[-1][0] == "done"
            and "remote_" not in response.text
        )
        return result

    with TestClient(app) as client:
        assert client.post(chat, json=request).status_code == 403
        client.get("/api/agent/status")
        assert (
            client.post(chat, json={**request, "cloud_consent": False}).json()["error"][
                "code"
            ]
            == "CONSENT_REQUIRED"
        )
        assert not fake.creation
        sent = events(client.post(chat, json=request))
        session = sent[0][1]["session_id"]
        path = "/api/agent/sessions/" + session
        assert sent[-1][1]["status"] == "completed"
        assert {t["name"] for t in fake.creation[0]["agent"]["tools"]} == {
            "get_workbench_snapshot",
            "inspect_asset",
            "simulate_what_if",
            "explain_plan_reconciliation",
            "get_decision_history",
        }
        assert client.post(chat, json=request).json()["session_id"] == session
        recover = {
            "mode": "recover",
            "session_id": session,
            "request_id": request["request_id"],
        }
        restored = events(client.post(chat, json=recover))
        assert [n for n, _ in restored] == [
            "session",
            "tool_result",
            "text_delta",
            "done",
        ]
        assert restored[2][1]["text"] == "比较" and restored[2][1]["op"] == "replace"
        assert len(fake.requests) == 2
        assert (
            client.post(chat, json={**recover, "message": "second"}).status_code == 422
        )
        assert (
            client.post(path + "/cancel", json={"request_id": str(uuid4())}).json()[
                "error"
            ]["code"]
            == "TURN_MISMATCH"
        )
        assert (
            client.post(
                path + "/cancel", json={"request_id": request["request_id"]}
            ).json()["status"]
            == "completed"
        )
        with TestClient(app) as other:
            other.get("/api/agent/status")
            for result in [other.post(chat, json=recover), other.delete(path)]:
                assert (
                    result.status_code == 404
                    and result.json()["error"]["code"] == "SESSION_NOT_FOUND"
                )
        fake.delete.return_value = SimpleNamespace(id="remote_session", deleted=False)
        assert client.delete(path).status_code == 502 and service.by_owner
        fake.delete.return_value = SimpleNamespace(id="remote_session", deleted=True)
        assert client.delete(path).json() == {"session_id": session, "deleted": True}
        assert (
            not service.by_owner and client.post(chat, json=recover).status_code == 404
        )


def test_cancel_pending_root_and_late_cancel_cannot_affect_next_turn(
    common_recommendation,
):
    from unittest.mock import AsyncMock
    from agent.turn import ManagedSession

    _, _, _, context, _ = common_recommendation
    fake = FakeManagedAPI()
    fake.events.create = AsyncMock()
    bridge = AgentBridge(fake.client, "synthetic")
    session = ManagedSession("remote_session")

    async def exchange():
        turn = session.reserve(uuid4(), context)
        assert await bridge.cancel(session, turn.request_id) == "cancelling"
        turn.submitted = True
        root = SimpleNamespace(
            id="remote_root",
            session_id=session.remote_id,
            status="waiting",
            subagent_id=None,
        )
        fake.roots.append(root)
        await bridge._handle_event(
            session,
            turn,
            SimpleNamespace(
                type="agent.session.requires_action",
                session=SimpleNamespace(id=session.remote_id, required_actions=[]),
            ),
        )
        assert turn.cancel_sent and session.active is turn
        assert await bridge.cancel(session, turn.request_id) == "cancelling"
        fake.events.create.assert_awaited_once_with(
            session.remote_id,
            events=[{"type": "agent.session.input.cancel"}],
            idempotency_key=f"cancel-{turn.request_id}",
        )
        with pytest.raises(BridgeError, match="active turn"):
            await bridge.delete(session)
        root.status = "cancelled"
        assert await bridge.cancel(session, turn.request_id) == "cancelled"
        next_turn = session.reserve(uuid4(), context)
        with pytest.raises(BridgeError) as conflict:
            await bridge.cancel(session, turn.request_id)
        assert conflict.value.code == "TURN_MISMATCH" and not next_turn.cancel_requested
        assert fake.events.create.await_count == 1

    asyncio.run(exchange())


def test_recovery_resubmits_cached_result_then_queries_saved_text(
    common_recommendation,
):
    from unittest.mock import AsyncMock
    from agent.turn import ManagedSession

    _, _, _, context, _ = common_recommendation
    fake = FakeManagedAPI()
    root = SimpleNamespace(
        id="remote_root",
        session_id="remote_session",
        subagent_id=None,
        status="waiting",
    )
    fake.roots.append(root)
    action = SimpleNamespace(
        type="function_call",
        turn_id=root.id,
        call_id="one",
        name="simulate_what_if",
        arguments={"overrides": {"monthly_budget_delta": 2000}},
    )
    fake.retrieve = AsyncMock(
        return_value=SimpleNamespace(id="remote_session", required_actions=[action])
    )
    fake.turns.items = SimpleNamespace(
        list=AsyncMock(return_value=SimpleNamespace(data=[], has_more=False))
    )
    fake.events.create = AsyncMock(side_effect=[TimeoutError(), None])
    execute = Mock(wraps=SIMULATION_TOOL.execute)
    bridge = AgentBridge(
        fake.client, "synthetic", [replace(SIMULATION_TOOL, execute=execute)]
    )
    session = ManagedSession("remote_session")

    async def exchange():
        turn = session.reserve(uuid4(), context)
        turn.upstream_id = root.id
        with pytest.raises(TimeoutError):
            await bridge._handle_actions(session, turn, [action])
        await bridge._reconcile(session, turn)
        assert (
            execute.call_count == 1
            and fake.events.create.await_args_list[0]
            == fake.events.create.await_args_list[1]
        )
        root.status = "completed"
        part = SimpleNamespace(type="output_text", text="recovered")
        item = SimpleNamespace(
            id="msg", turn_id=root.id, type="message", role="assistant", content=[part]
        )
        fake.turns.items.list.return_value = SimpleNamespace(
            data=[item], has_more=False
        )
        await bridge._reconcile(session, turn)
        assert (
            turn.parts[0, 0][1] == "recovered"
            and turn.status == "completed"
            and session.active is None
        )

    asyncio.run(exchange())


def test_slow_tool_timeout_keeps_two_worker_slots_and_suppresses_late_results(
    common_recommendation, monkeypatch
):
    import threading
    from agent import bridge as bridge_module
    from agent.tools import ToolOutcome
    from agent.turn import ManagedSession

    _, _, _, context, _ = common_recommendation
    release = threading.Event()
    count = []

    def slow(context, arguments):
        count.append(1)
        release.wait(4)
        return ToolOutcome("ok", {}, {})

    monkeypatch.setattr(bridge_module, "TOOL_TIMEOUT", 0.15)
    api = FakeManagedAPI()
    bridge = AgentBridge(
        api.client, "synthetic", [replace(SIMULATION_TOOL, execute=slow)]
    )

    async def exchange():
        turn = ManagedSession("remote_session").reserve(uuid4(), context)

        def action(i):
            return SimpleNamespace(
                type="function_call",
                turn_id="root",
                call_id=str(i),
                name=SIMULATION_TOOL.name,
                arguments={},
            )

        try:
            calls = await asyncio.gather(
                *(bridge._run_tool(turn, action(i)) for i in range(4))
            )
            assert len(count) == 2 and all(
                c.outcome.error["code"] == "TOOL_TIMEOUT" for c in calls
            )
            assert len([n for n, _ in turn.events if n == "tool_result"]) == 4
        finally:
            release.set()

    asyncio.run(exchange())


def test_ninth_tool_enters_confirmed_cancellation(common_recommendation):
    from unittest.mock import AsyncMock
    from agent.turn import ManagedSession
    from agent.tools import ToolOutcome

    _, _, _, context, _ = common_recommendation
    fake = FakeManagedAPI()
    root = SimpleNamespace(
        id="remote_root",
        session_id="remote_session",
        subagent_id=None,
        status="waiting",
    )
    fake.roots.append(root)

    async def record(session_id, events, idempotency_key):
        if events[0]["type"] == "agent.session.input.cancel":
            root.status = "cancelled"

    fake.events.create = AsyncMock(side_effect=record)
    execute = Mock(return_value=ToolOutcome("ok", {}, {}))
    bridge = AgentBridge(
        fake.client, "synthetic", [replace(SIMULATION_TOOL, execute=execute)]
    )

    async def run(session, turn, _):
        turn.submitted = True
        turn.upstream_id = root.id
        actions = [
            SimpleNamespace(
                type="function_call",
                name=SIMULATION_TOOL.name,
                turn_id=root.id,
                call_id=str(i),
                arguments={},
            )
            for i in range(9)
        ]
        await bridge._handle_actions(session, turn, actions)

    bridge._run_new = run

    async def exchange():
        session = ManagedSession("remote_session")
        turn = bridge.start(session, uuid4(), context, "test")
        await turn.task
        assert turn.status == "cancelled" and session.active is None
        assert execute.call_count == 8
        assert turn.events[-2][1]["code"] == "TOOL_LIMIT" and turn.events[-1] == (
            "done",
            {"status": "cancelled"},
        )

    asyncio.run(exchange())
