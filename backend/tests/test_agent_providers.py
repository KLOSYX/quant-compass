"""Exercise provider binding and lifecycle using local HTTP plus real Gemini serialization."""

import asyncio
from copy import deepcopy
import json
from uuid import uuid4
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.config import AgentConfig, provider_status
from agent.gemini_bridge import GeminiBridge
from agent.gemini_interactions import GeminiSession
from agent.registry import WORKBENCH_TOOLS
from agent.service import AgentService
from agent.tools import execute_bounded
from agent.turn import BridgeError
from api import agent_routes
from main import app
from tests import agent_fixtures
from tests.test_agent_session_and_routes import FakeManagedAPI, FakeStream, AgentBridge
from tests.test_gemini_sdk_contract import interaction

common_recommendation = agent_fixtures.common_recommendation
CONFIG = AgentConfig("fixture", "synthetic")


@pytest.mark.parametrize(
    "oa,gm,setting,expected",
    [
        (False, False, None, None),
        (False, True, None, "gemini"),
        (True, False, None, "openai"),
        (True, True, None, "openai"),
        (True, True, "gemini", "gemini"),
        (True, False, "gemini", None),
        (True, True, "other", None),
    ],
)
def test_offline_provider_selection(monkeypatch, oa, gm, setting, expected):
    for name, flag in (
        ("OPENAI_API_KEY", oa),
        ("QUANT_COMPASS_AGENT_MODEL", oa),
        ("GEMINI_API_KEY", gm),
        ("QUANT_COMPASS_GEMINI_MODEL", gm),
    ):
        monkeypatch.setenv(name, "fixture" if flag else "")
    if setting is None:
        monkeypatch.delenv("QUANT_COMPASS_AGENT_DEFAULT_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("QUANT_COMPASS_AGENT_DEFAULT_PROVIDER", setting)
    status = provider_status()
    assert status["configured"] == oa and status["default_provider"] == expected
    assert status["providers"]["gemini"]["configured"] == gm
    assert status["providers"]["openai"]["retention"] == status["retention"]


def output(text):
    return {"type": "model_output", "content": [{"type": "text", "text": text}]}


def check_gemini_declarations(sent, originals):
    assert [tool["name"] for tool in sent] == [tool["name"] for tool in originals]
    for declaration, original in zip(sent, originals, strict=True):
        if declaration["name"] != "simulate_what_if":
            assert declaration == original
            continue
        overrides = declaration["parameters"]["properties"]["overrides"]
        conflict = overrides["not"]
        assert (
            set(conflict["required"])
            == set(conflict["properties"])
            == {"monthly_budget", "monthly_budget_delta"}
        )
        branches = overrides["properties"]["investment_limits"]["items"]["anyOf"]
        assert {frozenset(b["required"]) for b in branches} == {
            frozenset({"code", "daily_limit"}),
            frozenset({"code", "monthly_limit"}),
        }
        for branch in branches:
            assert (
                branch["type"] == "object" and branch["additionalProperties"] is False
            )
            assert set(branch["properties"]) == {"code", "daily_limit", "monthly_limit"}
            for field in ("daily_limit", "monthly_limit"):
                assert branch["properties"][field] == {
                    "type": ["number", "null"],
                    "minimum": 0,
                }


def parse_events(response):
    assert response.status_code == 200 and response.headers["content-type"].startswith(
        "text/event-stream"
    )
    return [
        (part.splitlines()[0][7:], json.loads(part.splitlines()[1][6:]))
        for part in response.text.strip().split("\n\n")
        if not part.startswith(":")
    ]


def test_http_shared_tools_followup_ownership_and_partial_deletion(
    common_recommendation, monkeypatch
):
    path, _, _, ctx, _ = common_recommendation
    before = path.read_bytes()
    original_tools = deepcopy([tool.definition() for tool in WORKBENCH_TOOLS])
    arguments = {
        "get_workbench_snapshot": {"section": "assets"},
        "explain_plan_reconciliation": {"scope": "all"},
        "simulate_what_if": {"overrides": {"monthly_budget_delta": 2000}},
        "inspect_asset": {"code": "A"},
        "get_decision_history": {},
    }
    calls = [
        {
            "type": "function_call",
            "id": str(i),
            "name": tool.name,
            "arguments": arguments[tool.name],
        }
        for i, tool in enumerate(WORKBENCH_TOOLS)
    ]
    calls.append(
        {"type": "function_call", "id": "bad", "name": "other", "arguments": {}}
    )
    posts, deletes = [], []
    denied = True

    def handle(req):
        name = req.url.path.split("/")[-1]
        if req.method == "DELETE":
            deletes.append(name)
            return (
                httpx.Response(404, json={"error": {}})
                if denied and name == "i2"
                else httpx.Response(204)
            )
        if req.method == "POST":
            body = json.loads(req.content)
            posts.append(body)
            assert {d["name"] for d in body["tools"]} == set(arguments)
            assert not {"agent", "environment", "webhook_config"} & body.keys()
            return httpx.Response(
                200,
                json=interaction(
                    "i" + str(len(posts)),
                    "in_progress",
                    parent=body.get("previous_interaction_id"),
                ),
            )
        # Some completed snapshots still contain pending function requests.
        steps = (
            [output("before"), *calls, calls[0]] if name == "i1" else [output("after")]
        )
        return httpx.Response(
            200,
            json=interaction(
                name, "completed", steps, parent={"i2": "i1", "i3": "i2"}.get(name)
            ),
        )

    service = AgentService()
    service.gemini_bridge = GeminiBridge(
        CONFIG, transport=httpx.MockTransport(handle), worker_slots=service.worker_slots
    )
    fake = FakeManagedAPI()
    original_stream = FakeStream.__aiter__

    async def five_calls(reader):
        async for event in original_stream(reader):
            if event.type == "agent.session.requires_action":
                event.session.required_actions = [
                    SimpleNamespace(
                        type="function_call",
                        turn_id=fake.roots[-1].id,
                        call_id=item["id"],
                        name=item["name"],
                        arguments=item["arguments"],
                    )
                    for item in calls
                ]
            yield event

    monkeypatch.setattr(FakeStream, "__aiter__", five_calls)
    service.bridge = AgentBridge(
        fake.client, "fixture", worker_slots=service.worker_slots
    )
    service._owned.append(service.gemini_bridge)
    monkeypatch.setattr(agent_routes, "SERVICE", service)
    url = "/api/agent/chat"

    def payload(provider):
        return dict(
            mode="send",
            message="fixture",
            provider=provider,
            session_id=None,
            request_id=str(uuid4()),
            cloud_consent=True,
            workbench_context=ctx.model_dump(),
        )

    with TestClient(app) as client:
        client.get("/api/agent/status")
        msg = payload("gemini")
        assert client.post(url, json={**msg, "provider": None}).status_code == 422
        assert client.post(url, json={**msg, "cloud_consent": False}).status_code == 403
        sent = parse_events(client.post(url, json=msg))
        session = sent[0][1]["session_id"]
        assert (
            sent[0][1]["provider"] == "gemini" and sent[-1][1]["status"] == "completed"
        )
        assert len(posts) == 2 and posts[1]["previous_interaction_id"] == "i1"
        check_gemini_declarations(posts[0]["tools"], original_tools)
        assert posts[1]["tools"] == posts[0]["tools"]
        assert [tool.definition() for tool in WORKBENCH_TOOLS] == original_tools
        assert (
            "previous_interaction_id" not in posts[0]
            and "holdings" not in posts[0]["input"]
        )
        cards = {d["tool"]: d for n, d in sent if n == "tool_result"}
        for tool, wire, action in zip(WORKBENCH_TOOLS, posts[1]["input"], calls):
            expected = execute_bounded(tool, ctx, arguments[tool.name])
            assert expected.status == "ok" and cards[tool.name]["data"] == expected.data
            assert (
                wire["call_id"] == action["id"]
                and json.loads(wire["result"][0]["text"]) == expected.model_data
            )
        assert posts[1]["input"][-1]["is_error"] and len(posts[1]["input"]) == 6
        text = [d for n, d in sent if n == "text_delta"]
        assert [d["text"] for d in text] == ["before", "after"] and text[0][
            "part_id"
        ] != text[1]["part_id"]
        recover = dict(mode="recover", request_id=msg["request_id"], session_id=session)
        assert (
            parse_events(client.post(url, json=recover))[-1][1]["status"] == "completed"
            and len(posts) == 2
        )
        assert (
            client.post(url, json={**msg, "provider": "openai"}).json()["error"]["code"]
            == "PROVIDER_MISMATCH"
        )
        assert (
            client.post(
                url, json={**payload("openai"), "session_id": session}
            ).status_code
            == 409
        )
        assert not fake.creation
        old = payload("openai")
        del old["provider"]
        openai_events = parse_events(client.post(url, json=old))
        assert openai_events[0][1]["provider"] == "openai"
        openai_cards = {
            d["tool"]: d["data"] for n, d in openai_events if n == "tool_result"
        }
        assert openai_cards == {tool: card["data"] for tool, card in cards.items()}
        oa_results = [
            body
            for body, _ in fake.requests
            if body["type"] == "agent.session.input.tool_result"
        ]
        for oa, gm in zip(oa_results, posts[1]["input"], strict=True):
            assert oa["call_id"] == gm["call_id"]
            google_result = json.loads(gm["result"][0]["text"])
            if oa["success"]:
                assert json.loads(oa["output"]) == google_result
            else:
                assert oa["error"] == google_result["code"]
        follow = parse_events(
            client.post(url, json={**payload("gemini"), "session_id": session})
        )
        assert (
            follow[-1][1]["status"] == "completed"
            and posts[-1]["previous_interaction_id"] == "i2"
        )
        with TestClient(app) as foreign:
            foreign.get("/api/agent/status")
            assert foreign.post(url, json=recover).status_code == 404
        address = "/api/agent/sessions/" + session
        assert client.delete(address).status_code == 502 and deletes == ["i3", "i2"]
        assert (
            client.post(
                url, json={**payload("gemini"), "session_id": session}
            ).status_code
            == 409
        )
        denied = False
        assert client.delete(address).json() == {"session_id": session, "deleted": True}
        assert deletes == ["i3", "i2", "i2", "i1"] and len(posts) == 3
        repeated = client.post(url, json=msg)
        assert repeated.status_code == 409 and "session_id" not in repeated.json()
        assert client.post(url, json=recover).status_code == 404 and len(posts) == 3
        original = dict(
            mode="recover",
            session_id=openai_events[0][1]["session_id"],
            request_id=old["request_id"],
        )
        assert (
            parse_events(client.post(url, json=original))[0][1]["provider"] == "openai"
        )
    assert before == path.read_bytes()


@pytest.mark.parametrize("unknown_child", [False, True])
def test_uncertain_create_never_reposts_or_cancels_parent(
    common_recommendation, unknown_child
):
    _, _, _, ctx, _ = common_recommendation
    requests = []

    def handle(req):
        requests.append((req.method, req.url.path))
        if req.method == "POST":
            if unknown_child and len(requests) == 1:
                return httpx.Response(200, json=interaction("parent", "in_progress"))
            return httpx.Response(503, json={"error": {"message": "untrusted"}})
        return httpx.Response(
            200,
            json=interaction(
                "parent",
                "requires_action",
                [
                    dict(
                        type="function_call",
                        id="1",
                        name="get_workbench_snapshot",
                        arguments={},
                    )
                ],
            ),
        )

    async def exercise():
        bridge = GeminiBridge(CONFIG, transport=httpx.MockTransport(handle))
        session = GeminiSession("")
        try:
            turn = bridge.start(session, uuid4(), ctx, "test")
            await turn.task
            assert (
                turn.status == "unconfirmed"
                and session.active is turn
                and turn.upstream_id is None
            )
            assert len([r for r in requests if r[0] == "POST"]) == (
                2 if unknown_child else 1
            )
            trace = list(requests)
            assert bridge.recover(session, turn.request_id) is turn
            assert await bridge.cancel(session, turn.request_id) == "cancelling"
            with pytest.raises(BridgeError, match="active turn"):
                await bridge.delete(session)
            assert trace == requests
        finally:
            await bridge.close()

    asyncio.run(exercise())


def test_cancel_while_creating_child_waits_for_exact_id(common_recommendation):
    _, _, _, ctx, _ = common_recommendation

    async def exercise():
        started, release = asyncio.Event(), asyncio.Event()
        cancelled = []

        async def handle(req):
            if req.url.path.endswith("/cancel"):
                cancelled.append(req.url.path)
                return httpx.Response(
                    200, json=interaction("child", "cancelled", parent="parent")
                )
            if req.method == "POST":
                body = json.loads(req.content)
                if "previous_interaction_id" in body:
                    started.set()
                    await release.wait()
                    return httpx.Response(
                        200, json=interaction("child", "in_progress", parent="parent")
                    )
                return httpx.Response(200, json=interaction("parent", "in_progress"))
            if req.url.path.endswith("/parent"):
                return httpx.Response(
                    200,
                    json=interaction(
                        "parent",
                        "requires_action",
                        [
                            dict(
                                type="function_call",
                                id="c",
                                name="get_workbench_snapshot",
                                arguments={},
                            )
                        ],
                    ),
                )
            return httpx.Response(
                200,
                json=interaction(
                    "child",
                    "cancelled" if cancelled else "in_progress",
                    parent="parent",
                ),
            )

        bridge = GeminiBridge(CONFIG, transport=httpx.MockTransport(handle))
        session = GeminiSession("")
        try:
            turn = bridge.start(session, uuid4(), ctx, "test")
            await asyncio.wait_for(started.wait(), 3)
            assert (
                await bridge.cancel(session, turn.request_id) == "cancelling"
                and not cancelled
            )
            release.set()
            await turn.task
            assert turn.status == "cancelled" and cancelled == [
                "/v1beta/interactions/child/cancel"
            ]
            next_turn = bridge.start(session, uuid4(), ctx, "next")
            with pytest.raises(BridgeError, match="active turn"):
                await bridge.cancel(session, turn.request_id)
            assert await bridge.cancel(session, next_turn.request_id) == "cancelled"
            await next_turn.task
            assert next_turn.status == "cancelled" and len(cancelled) == 1
        finally:
            await bridge.close()

    asyncio.run(exercise())
