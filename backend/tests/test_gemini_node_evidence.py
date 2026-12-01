"""Verify Gemini chain identity, snapshot replacement and Stop at the wire boundary."""

import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from agent.config import AgentConfig
from agent.gemini_bridge import GeminiBridge
from agent.gemini_interactions import GeminiSession, Node
from agent.service import event_stream
from agent.turn import BridgeError, MAX_TEXT_BYTES
from tests.agent_fixtures import common_recommendation as common_fixture
from tests.test_gemini_sdk_contract import interaction, stream

common_recommendation = common_fixture


def bridge_for(handler):
    return GeminiBridge(
        AgentConfig("model", "fixture"), transport=httpx.MockTransport(handler)
    )


def output(text):
    return {"type": "model_output", "content": [{"type": "text", "text": text}]}


@pytest.mark.parametrize("needs_tool", [False, True])
def test_terminal_notification_reads_same_node_before_finishing(
    common_recommendation, needs_tool
):
    sent, reads = [], []
    call = {
        "type": "function_call",
        "name": "get_workbench_snapshot",
        "id": "c1",
        "arguments": {},
    }

    def handle(req):
        if req.method == "POST":
            body = json.loads(req.content)
            sent.append(body)
            parent = body.get("previous_interaction_id")
            node = "child" if parent else "root"
            return httpx.Response(
                200, json=interaction(node, "in_progress", parent=parent)
            )
        node = req.url.path.rsplit("/", 1)[-1]
        parent = "root" if node == "child" else None
        status = "requires_action" if needs_tool and node == "root" else "completed"
        if req.url.params.get("stream"):
            reads.append((node, "stream"))
            envelope = interaction(node, status)
            del envelope["steps"], envelope["previous_interaction_id"]
            return stream(
                {"event_type": "interaction.completed", "interaction": envelope}
            )
        streamed = (node, "stream") in reads
        reads.append((node, "get"))
        steps = [call] if status == "requires_action" else [output("confirmed")]
        return httpx.Response(
            200,
            json=interaction(
                node,
                status if streamed else "in_progress",
                steps if streamed else [],
                parent,
            ),
        )

    async def check():
        bridge, session = bridge_for(handle), GeminiSession("")
        try:
            turn = bridge.start(session, uuid4(), common_recommendation[3], "test")
            await turn.task
            nodes = ["root", "child"] if needs_tool else ["root"]
            assert reads == [
                (node, op) for node in nodes for op in ("get", "stream", "get")
            ]
            assert turn.status == "completed" and session.remote_id == nodes[-1]
            assert [text for _, text in turn.parts.values()] == ["confirmed"]
            assert len(sent) == len(nodes)
            if needs_tool:
                assert sent[1]["previous_interaction_id"] == "root"
                assert [
                    (item["type"], item["call_id"]) for item in sent[1]["input"]
                ] == [("function_result", "c1")]
        finally:
            await bridge.close()

    asyncio.run(check())


@pytest.mark.parametrize(
    "invalid_at, change",
    [
        ("notice", {"id": "other"}),
        ("notice", {"previous_interaction_id": "other"}),
        ("notice", {"steps": None}),
        ("snapshot", {"id": "other"}),
        ("snapshot", {"previous_interaction_id": "other"}),
        ("snapshot", {}),
    ],
)
def test_incomplete_notice_never_substitutes_for_checked_snapshot(
    common_recommendation, invalid_at, change
):
    notified = False
    post_count = final_gets = 0

    def handle(req):
        nonlocal notified, post_count, final_gets
        if req.method == "POST":
            post_count += 1
        elif req.url.params.get("stream") or notified:
            obj = interaction("root", "completed")
            del obj["steps"]
            if req.url.params.get("stream"):
                notified = True
                if invalid_at == "notice":
                    obj.update(change)
                return stream(
                    {"event_type": "interaction.completed", "interaction": obj}
                )
            final_gets += 1
            if change:
                obj["steps"] = [output("unverified")]
            obj.update(change)
            return httpx.Response(200, json=obj)
        return httpx.Response(200, json=interaction("root", "in_progress"))

    async def check():
        bridge, session = bridge_for(handle), GeminiSession("")
        try:
            turn = bridge.start(session, uuid4(), common_recommendation[3], "test")
            await turn.task
            assert (
                notified
                and post_count == 1
                and final_gets == int(invalid_at == "snapshot")
            )
            assert turn.status == "unconfirmed" and session.active is turn
            assert not session.remote_id and not turn.parts and not turn.tool_calls
        finally:
            await bridge.close()

    asyncio.run(check())


@pytest.mark.parametrize(
    "wire_fields, accepted",
    [
        ({}, True),
        ({"previous_interaction_id": "root"}, True),
        ({"previous_interaction_id": None}, False),
        ({"previous_interaction_id": ""}, False),
    ],
)
def test_child_checks_parent_when_supplied(wire_fields, accepted):
    saved = interaction("child", "completed")
    del saved["previous_interaction_id"]
    saved.update(wire_fields)

    async def check():
        bridge = bridge_for(lambda request: httpx.Response(200, json=saved))
        try:
            node = Node("child", "root")
            if accepted:
                assert (await bridge._get(node)).id == node.id
            else:
                with pytest.raises(BridgeError) as error:
                    await bridge._get(node)
                assert error.value.code == "UPSTREAM_ERROR"
        finally:
            await bridge.close()

    asyncio.run(check())


def test_recovery_retracts_only_current_node_parts(common_recommendation):
    replies = iter(
        [
            [output("draft"), output("withdrawn")],
            [{"type": "thought"}, output("confirmed")],
            [],
        ]
    )

    async def check():
        bridge = bridge_for(
            lambda req: httpx.Response(
                200, json=interaction("child", "completed", next(replies), "root")
            )
        )
        turn = GeminiSession("").reserve(uuid4(), common_recommendation[3])
        root, child = Node("root", None), Node("child", "root")
        turn.publish_text(root.position(turn, 0), 0, "ancestor", replace=False)
        try:
            child.snapshot(turn, await bridge._get(child))
            draft, other = [
                turn.parts[position, 0][0] for position in child.positions.values()
            ]
            child.snapshot(turn, await bridge._get(child))
            assert list(turn.parts.values())[1:] == [(draft, ""), (other, "confirmed")]
            child.snapshot(turn, await bridge._get(child))
            assert [text for _, text in turn.parts.values()] == ["ancestor", "", ""]
            assert [
                data["part_id"]
                for name, data in turn.events
                if name == "text_delta"
                and data["op"] == "replace"
                and data["text"] == ""
            ] == [draft, other]
            assert not child.model_steps
        finally:
            await bridge.close()

    asyncio.run(check())


def test_recovery_orders_child_by_snapshot_steps_at_byte_limit(common_recommendation):
    async def check():
        session = GeminiSession("")
        turn = session.reserve(uuid4(), common_recommendation[3])
        root, child = Node("root", None), Node("child", "root")
        root.replace_texts(turn, {7: "parent"})
        remaining = MAX_TEXT_BYTES - len(b"parentB")
        moved = "界" * (remaining // 3) + "x" * (remaining % 3)
        child.replace_texts(turn, {1: "B", 4: moved})
        original = dict(turn.parts)
        bridge = bridge_for(
            lambda req: httpx.Response(
                200,
                json=interaction(
                    "child", "completed", [output(moved), output("B")], "root"
                ),
            )
        )
        try:
            child.snapshot(turn, await bridge._get(child))
            session.finish(turn, "completed")
            frames = [
                json.loads(frame.splitlines()[1][6:])
                async for frame in event_stream(session, turn, "recover")
                if frame.startswith("event: text_delta\n")
            ]
            assert [frame["text"] for frame in frames if frame["text"]] == [
                "parent",
                moved,
                "B",
            ]
            assert len({frame["output_index"] for frame in frames}) == len(frames)
            by_part = {frame["part_id"]: frame for frame in frames}
            for (position, _), (part_id, text) in original.items():
                assert by_part[part_id]["output_index"] == position
                assert by_part[part_id]["text"] == ("" if text == moved else text)
            assert (
                sum(len(frame["text"].encode()) for frame in frames) == MAX_TEXT_BYTES
            )
        finally:
            await bridge.close()

    asyncio.run(check())


@pytest.mark.parametrize("raced_to_completion", [False, True])
def test_text_limit_preserves_cancel_and_terminal_evidence(
    common_recommendation, raced_to_completion
):
    large = "界" * (MAX_TEXT_BYTES // 3 + 1)
    streamed = stopped = False
    trace = []

    def handle(req):
        nonlocal streamed, stopped
        trace.append((req.method, req.url.path))
        if req.url.params.get("stream"):
            streamed = True
            return stream(
                {
                    "event_type": "step.start",
                    "index": 0,
                    "step": {"type": "model_output"},
                },
                {
                    "event_type": "step.delta",
                    "index": 0,
                    "delta": {"type": "text", "text": large},
                },
            )
        if req.url.path.endswith("/cancel"):
            stopped = True
        state = (
            "cancelled"
            if stopped
            else "completed"
            if streamed and raced_to_completion
            else "in_progress"
        )
        return httpx.Response(
            200, json=interaction("known", state, [output(large)] if streamed else [])
        )

    async def check():
        bridge = bridge_for(handle)
        session = GeminiSession("")
        try:
            turn = bridge.start(session, uuid4(), common_recommendation[3], "test")
            await turn.task
            expected = "completed" if raced_to_completion else "cancelled"
            assert (
                turn.status == await bridge.cancel(session, turn.request_id) == expected
            )
            assert trace.count(("POST", "/v1beta/interactions/known/cancel")) == int(
                not raced_to_completion
            )
            assert trace[-1] == ("GET", "/v1beta/interactions/known")
            assert (session.remote_id == "known") == raced_to_completion
            assert not session.active and not any(
                text for _, text in turn.parts.values()
            )
            assert any(
                name == "error" and data["code"] == "RESULT_TOO_LARGE"
                for name, data in turn.events
            )
            assert large not in repr(turn.events)
        finally:
            await bridge.close()

    asyncio.run(check())
