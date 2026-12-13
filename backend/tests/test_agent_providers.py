"""Tests for LocalAgentRuntime, OpenAIChatAdapter, GeminiGenerateAdapter, and dual-provider isolation."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from agent.bridge import LocalAgentRuntime
from agent.config import AgentConfig
from agent.model_adapters import (
    GeminiGenerateAdapter,
    OpenAIChatAdapter,
    StepOutcome,
    ToolAction,
    _gemini_tool_declaration,
    _openai_tool_schema,
)
from agent.registry import WORKBENCH_TOOLS
from agent.service import AgentService
from api import agent_routes
from main import app
from tests import agent_fixtures

common_recommendation = agent_fixtures.common_recommendation


class _AsyncIter:
    def __init__(self, items):
        self._items = list(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._items:
            raise StopAsyncIteration
        return self._items.pop(0)

    async def close(self):
        return None


def parse_events(response):
    assert response.status_code == 200 and response.headers["content-type"].startswith(
        "text/event-stream"
    )
    return [
        (part.splitlines()[0][7:], json.loads(part.splitlines()[1][6:]))
        for part in response.text.strip().split("\n\n")
        if not part.startswith(":")
    ]


def test_openai_and_gemini_tool_schemas_are_valid_for_all_workbench_tools():
    original = deepcopy([tool.definition() for tool in WORKBENCH_TOOLS])
    oa_schemas = [_openai_tool_schema(tool) for tool in WORKBENCH_TOOLS]
    gm_decls = [_gemini_tool_declaration(tool) for tool in WORKBENCH_TOOLS]
    assert len(oa_schemas) == len(WORKBENCH_TOOLS) == 7
    assert {s["function"]["name"] for s in oa_schemas} == {
        t.name for t in WORKBENCH_TOOLS
    }
    assert {d.name for d in gm_decls} == {t.name for t in WORKBENCH_TOOLS}
    assert [tool.definition() for tool in WORKBENCH_TOOLS] == original


def test_openai_chat_adapter_streams_text_and_reassembles_fragmented_tool_calls():
    async def run():
        seen_calls = []

        async def create(**kwargs):
            seen_calls.append(kwargs)
            return _AsyncIter(
                [
                    SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(content="Hello ", tool_calls=None)
                            )
                        ]
                    ),
                    SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(
                                    content="world",
                                    tool_calls=[
                                        SimpleNamespace(
                                            index=0,
                                            id="call_1",
                                            function=SimpleNamespace(
                                                name="inspect_", arguments='{"co'
                                            ),
                                        )
                                    ],
                                )
                            )
                        ]
                    ),
                    SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(
                                    content=None,
                                    tool_calls=[
                                        SimpleNamespace(
                                            index=0,
                                            id=None,
                                            function=SimpleNamespace(
                                                name="asset", arguments='de":"A"}'
                                            ),
                                        )
                                    ],
                                )
                            )
                        ]
                    ),
                ]
            )

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            close=lambda: asyncio.sleep(0),
        )
        adapter = OpenAIChatAdapter(fake_client, "deepseek-chat")
        deltas = []
        step = await adapter.stream_step(
            [{"role": "user", "content": "hi"}],
            instructions="sys",
            tools=WORKBENCH_TOOLS,
            on_text=deltas.append,
        )
        assert "".join(deltas) == "Hello world"
        assert step.text == "Hello world"
        assert len(step.tool_calls) == 1
        assert step.tool_calls[0].call_id == "call_1"
        assert step.tool_calls[0].name == "inspect_asset"
        assert step.tool_calls[0].arguments == {"code": "A"}
        assert seen_calls[0]["stream"] is True
        assert seen_calls[0]["messages"][0] == {"role": "system", "content": "sys"}
        await adapter.close()

    asyncio.run(run())


def test_gemini_generate_adapter_streams_text_function_calls_and_thought_signatures():
    async def run():
        seen_calls = []

        async def generate_content_stream(**kwargs):
            seen_calls.append(kwargs)
            sig = b"sig-bytes"
            return _AsyncIter(
                [
                    SimpleNamespace(
                        candidates=[
                            SimpleNamespace(
                                content=SimpleNamespace(
                                    parts=[
                                        genai_types.Part(
                                            text="Thinking...", thought=True
                                        ),
                                        genai_types.Part(text="Answer "),
                                    ]
                                )
                            )
                        ]
                    ),
                    SimpleNamespace(
                        candidates=[
                            SimpleNamespace(
                                content=SimpleNamespace(
                                    parts=[
                                        genai_types.Part(
                                            function_call=genai_types.FunctionCall(
                                                id="gm_1",
                                                name="get_portfolio_diagnostics",
                                                args={"window_months": 6},
                                            ),
                                            thought_signature=sig,
                                        )
                                    ]
                                )
                            )
                        ]
                    ),
                ]
            )

        fake_client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(generate_content_stream=generate_content_stream),
                aclose=lambda: asyncio.sleep(0),
            ),
            close=lambda: None,
        )
        adapter = GeminiGenerateAdapter(fake_client, "gemini-2.5-flash")
        deltas = []
        step = await adapter.stream_step(
            [{"role": "user", "content": "brief"}],
            instructions="sys",
            tools=WORKBENCH_TOOLS,
            on_text=deltas.append,
        )
        assert deltas == ["Answer "]
        assert len(step.tool_calls) == 1
        assert step.tool_calls[0].name == "get_portfolio_diagnostics"
        assert step.tool_calls[0].arguments == {"window_months": 6}
        # Verify thought_signature is preserved when converting follow-up history to Gemini contents
        follow_contents = adapter._to_contents(
            [
                {"role": "user", "content": "brief"},
                step.assistant_record,
                {
                    "role": "tool",
                    "call_id": "gm_1",
                    "name": "get_portfolio_diagnostics",
                    "content": '{"ok":true}',
                },
            ]
        )
        assert follow_contents[1].role == "model"
        assert any(
            p.thought_signature == b"sig-bytes" for p in follow_contents[1].parts
        )
        assert follow_contents[2].role == "user"
        assert (
            follow_contents[2].parts[0].function_response.name
            == "get_portfolio_diagnostics"
        )
        await adapter.close()

    asyncio.run(run())


def test_local_runtime_executes_all_six_tools_keeps_history_and_isolates_providers(
    common_recommendation, monkeypatch
):
    path, _, _, ctx, _ = common_recommendation
    before = path.read_bytes()
    arguments = {
        "get_workbench_snapshot": {"section": "assets"},
        "explain_plan_reconciliation": {"scope": "all"},
        "simulate_what_if": {"overrides": {"monthly_budget_delta": 2000}},
        "inspect_asset": {"code": "A"},
        "get_decision_history": {},
        "get_portfolio_diagnostics": {},
        "run_python_analysis": {
            "code": "result = {'sum': 1 + 2}",
            "purpose": "test",
            "include_workbench_data": False,
        },
    }

    class ScriptedAdapter:
        def __init__(self, provider):
            self.provider = provider
            self.calls = []

        async def close(self):
            return None

        async def stream_step(self, history, *, instructions, tools, on_text):
            self.calls.append((list(history), [t.name for t in tools]))
            if len(self.calls) == 1:
                on_text("Checking ")
                actions = [
                    ToolAction(
                        call_id=f"c{i}", name=t.name, arguments=arguments[t.name]
                    )
                    for i, t in enumerate(WORKBENCH_TOOLS)
                ]
                actions.append(
                    ToolAction(call_id="bad", name="forbidden", arguments={})
                )
                return StepOutcome(
                    text="Checking ",
                    tool_calls=actions,
                    assistant_record={
                        "role": "assistant",
                        "content": "Checking ",
                        "tool_calls": [
                            {
                                "call_id": a.call_id,
                                "name": a.name,
                                "arguments": a.arguments,
                                "raw_arguments": json.dumps(a.arguments),
                            }
                            for a in actions
                        ],
                    },
                )
            on_text("Done.")
            return StepOutcome(
                text="Done.",
                tool_calls=[],
                assistant_record={
                    "role": "assistant",
                    "content": "Done.",
                    "tool_calls": [],
                },
            )

    service = AgentService()
    gm_adapter = ScriptedAdapter("gemini")
    oa_adapter = ScriptedAdapter("openai")
    service.gemini_bridge = LocalAgentRuntime(
        gm_adapter, worker_slots=service.worker_slots
    )
    service.bridge = LocalAgentRuntime(oa_adapter, worker_slots=service.worker_slots)
    service._owned.extend([service.gemini_bridge, service.bridge])
    monkeypatch.setattr(agent_routes, "SERVICE", service)

    def body(provider, session_id=None, message="hello"):
        return {
            "mode": "send",
            "provider": provider,
            "session_id": session_id,
            "request_id": str(uuid4()),
            "message": message,
            "workbench_context": ctx.model_dump(by_alias=True),
            "cloud_consent": True,
        }

    with TestClient(app) as client:
        status = client.get("/api/agent/status").json()
        assert status["retention"] == "local_session"
        assert status["providers"]["gemini"]["retention"] == "local_session"
        assert status["providers"]["openai"]["retention"] == "local_session"

        first = parse_events(client.post("/api/agent/chat", json=body("gemini")))
        sid = first[0][1]["session_id"]
        assert first[0][1]["provider"] == "gemini"
        assert first[-1][1]["status"] == "completed"
        tool_cards = [data for name, data in first if name == "tool_result"]
        assert len(tool_cards) == len(WORKBENCH_TOOLS)
        assert all(card["status"] == "ok" for card in tool_cards)
        # Second call received all 6 valid tool outputs + 1 TOOL_NOT_ALLOWED error
        second_hist = gm_adapter.calls[1][0]
        tool_msgs = [m for m in second_hist if m["role"] == "tool"]
        assert len(tool_msgs) == len(WORKBENCH_TOOLS) + 1
        assert json.loads(tool_msgs[-1]["content"]) == {"code": "TOOL_NOT_ALLOWED"}

        # Cross-provider mismatch returns 409
        mismatch = client.post("/api/agent/chat", json=body("openai", sid))
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "PROVIDER_MISMATCH"

        # Follow-up turn preserves local multi-turn history
        follow = parse_events(
            client.post("/api/agent/chat", json=body("gemini", sid, "follow"))
        )
        assert follow[-1][1]["status"] == "completed"
        assert len(gm_adapter.calls[2][0]) > len(gm_adapter.calls[0][0])

        # Instant local delete clears session
        deleted = client.delete(f"/api/agent/sessions/{sid}")
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True

    assert path.read_bytes() == before


def test_custom_openai_compatible_base_url_preserves_explicit_paths():
    cfg_root = AgentConfig(
        model="deepseek-chat", api_key="sk-1", base_url="https://api.deepseek.com"
    )
    assert str(cfg_root.client().base_url).rstrip("/") == "https://api.deepseek.com/v1"

    cfg_custom = AgentConfig(
        model="glm-4.5",
        api_key="sk-2",
        base_url="https://open.bigmodel.cn/api/paas/v4",
    )
    assert (
        str(cfg_custom.client().base_url).rstrip("/")
        == "https://open.bigmodel.cn/api/paas/v4"
    )


def test_trim_history_aligns_on_user_turn_boundary_and_gemini_omits_synthetic_id():
    from agent.bridge import trim_history

    long_history = []
    for i in range(15):
        long_history.extend(
            [
                {"role": "user", "content": f"q{i}"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"call_id": f"c{i}"}],
                },
                {"role": "tool", "call_id": f"c{i}", "name": "t", "content": "{}"},
                {"role": "assistant", "content": f"a{i}", "tool_calls": []},
            ]
        )
    trimmed = trim_history(long_history, limit=40)
    assert len(trimmed) <= 40
    assert trimmed[0]["role"] == "user"

    # Gemini FunctionCall with id=None must NOT pass a synthetic id to FunctionResponse
    async def run():
        closed = False

        class ClosableIter(_AsyncIter):
            async def aclose(self):
                nonlocal closed
                closed = True

        async def gen_stream(**kwargs):
            return ClosableIter(
                [
                    SimpleNamespace(
                        candidates=[
                            SimpleNamespace(
                                content=SimpleNamespace(
                                    parts=[
                                        genai_types.Part(
                                            function_call=genai_types.FunctionCall(
                                                id=None,
                                                name="get_workbench_snapshot",
                                                args={},
                                            )
                                        )
                                    ]
                                )
                            )
                        ]
                    )
                ]
            )

        fake_client = SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(generate_content_stream=gen_stream),
                aclose=lambda: asyncio.sleep(0),
            ),
            close=lambda: None,
        )
        adapter = GeminiGenerateAdapter(fake_client, "gemini-2.5-flash")
        step = await adapter.stream_step(
            [{"role": "user", "content": "hi"}],
            instructions="sys",
            tools=WORKBENCH_TOOLS,
            on_text=lambda _: None,
        )
        assert closed is True
        assert step.tool_calls[0].upstream_id is None
        contents = adapter._to_contents(
            [
                {"role": "user", "content": "hi"},
                step.assistant_record,
                {
                    "role": "tool",
                    "call_id": step.tool_calls[0].call_id,
                    "upstream_id": step.tool_calls[0].upstream_id,
                    "name": "get_workbench_snapshot",
                    "content": '{"ok":true}',
                },
            ]
        )
        assert contents[2].parts[0].function_response.id is None

    asyncio.run(run())


def test_gemini_from_config_avoids_aiohttp_streaming_bug_and_honors_proxy_setting():
    async def run():
        cfg_direct = AgentConfig(
            model="gemini-2.5-flash", api_key="test-key-direct", use_system_proxy=False
        )
        adapter_direct = GeminiGenerateAdapter.from_config(cfg_direct)
        try:
            api_client = adapter_direct._client._api_client
            assert api_client._use_aiohttp() is False
            assert api_client._async_httpx_client._trust_env is False
        finally:
            await adapter_direct.close()

        cfg_proxy = AgentConfig(
            model="gemini-2.5-flash", api_key="test-key-proxy", use_system_proxy=True
        )
        adapter_proxy = GeminiGenerateAdapter.from_config(cfg_proxy)
        try:
            api_client = adapter_proxy._client._api_client
            assert api_client._use_aiohttp() is False
            assert api_client._async_httpx_client._trust_env is True
        finally:
            await adapter_proxy.close()

        # Verify real google-genai SSE streaming through httpx.MockTransport
        sse_body = (
            'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"Brief ready"}]}}]}\n\n'
        ).encode("utf-8")

        async def mock_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                content=sse_body,
            )

        adapter_stream = GeminiGenerateAdapter.from_config(
            cfg_direct, transport=httpx.MockTransport(mock_handler)
        )
        try:
            deltas = []
            outcome = await adapter_stream.stream_step(
                [{"role": "user", "content": "brief"}],
                instructions="sys",
                tools=WORKBENCH_TOOLS,
                on_text=deltas.append,
            )
            assert deltas == ["Brief ready"]
            assert outcome.text == "Brief ready"
        finally:
            await adapter_stream.close()

    asyncio.run(run())


def test_upstream_error_provides_actionable_safe_details_and_runtime_logs_failure(
    common_recommendation, caplog
):
    from agent.model_adapters import upstream_error
    from agent.turn import ManagedSession

    conn_err = upstream_error(httpx.ConnectError("connection refused"))
    assert conn_err.code == "UPSTREAM_ERROR"
    assert conn_err.retryable is True
    assert "network" in str(conn_err).lower() or "proxy" in str(conn_err).lower()

    not_found = upstream_error(
        genai_errors.ClientError(404, {"error": {"message": "secret-body"}})
    )
    assert not_found.code == "UPSTREAM_ERROR"
    assert not_found.retryable is False
    assert "404" in str(not_found)
    assert "secret-body" not in str(not_found)

    server_err = upstream_error(
        genai_errors.ServerError(503, {"error": {"message": "overloaded"}})
    )
    assert server_err.code == "UPSTREAM_ERROR"
    assert server_err.retryable is True
    assert "503" in str(server_err)

    internal_err = upstream_error(
        TypeError("StreamReader.readline() got an unexpected keyword argument")
    )
    assert internal_err.code == "UPSTREAM_ERROR"
    assert internal_err.retryable is False
    assert "StreamReader" not in str(internal_err)

    class _ExplodingAdapter:
        provider = "gemini"

        async def close(self):
            return None

        async def stream_step(self, history, *, instructions, tools, on_text):
            raise TypeError(
                "StreamReader.readline() got an unexpected keyword argument"
            )

    _, _, _, context, _ = common_recommendation

    async def run():
        runtime = LocalAgentRuntime(_ExplodingAdapter())
        session = ManagedSession(provider="gemini")
        turn = runtime.start(session, uuid4(), context, "sensitive-user-prompt-text")
        await turn.task
        assert turn.status == "failed"

    with caplog.at_level("WARNING", logger="agent.bridge"):
        asyncio.run(run())

    assert any(
        "UPSTREAM_ERROR" in rec.message and "TypeError" in rec.message
        for rec in caplog.records
    )
    assert all(
        "sensitive-user-prompt-text" not in rec.message for rec in caplog.records
    )
