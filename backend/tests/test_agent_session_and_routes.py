"""P1 tests the managed session bridge before mounting the production routes."""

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
from tests import test_agent_tools

common_recommendation = test_agent_tools.common_recommendation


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
    before = test_agent_tools.audit_tables(path)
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
    assert test_agent_tools.audit_tables(path) == before
