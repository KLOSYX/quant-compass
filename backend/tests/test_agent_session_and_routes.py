"""Tests for local agent HTTP routes, SSE recovery, cancellation, and error isolation."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from agent.bridge import LocalAgentRuntime
from agent.model_adapters import StepOutcome, ToolAction
from agent.registry import WORKBENCH_TOOLS
from agent.service import AgentService
from agent.turn import BridgeError
from api import agent_routes
from main import app
from tests import agent_fixtures

common_recommendation = agent_fixtures.common_recommendation


class _BlockingAdapter:
    provider = "openai"

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def close(self):
        return None

    async def stream_step(self, history, *, instructions, tools, on_text):
        self.calls += 1
        on_text("部分回答")
        self.started.set()
        await self.release.wait()
        return StepOutcome(
            text="部分回答",
            tool_calls=[],
            assistant_record={
                "role": "assistant",
                "content": "部分回答",
                "tool_calls": [],
            },
        )


class _FailingAdapter:
    provider = "openai"

    async def close(self):
        return None

    async def stream_step(self, history, *, instructions, tools, on_text):
        raise BridgeError("UPSTREAM_AUTH", "Invalid key.")


def _parse_sse(response):
    assert response.status_code == 200 and response.headers["content-type"].startswith(
        "text/event-stream"
    )
    return [
        (block.splitlines()[0][7:], json.loads(block.splitlines()[1][6:]))
        for block in response.text.strip().split("\n\n")
        if block and not block.startswith(":")
    ]


def test_agent_http_stream_recovery_cancel_and_delete(
    common_recommendation, monkeypatch
):
    _, _, _, context, _ = common_recommendation

    class SimpleAdapter:
        provider = "openai"

        def __init__(self):
            self.seen_tools = []
            self.step = 0

        async def close(self):
            return None

        async def stream_step(self, history, *, instructions, tools, on_text):
            self.seen_tools = [t.name for t in tools]
            self.step += 1
            if self.step == 1:
                return StepOutcome(
                    tool_calls=[
                        ToolAction(
                            call_id="c1",
                            name="explain_plan_reconciliation",
                            arguments={"scope": "cash"},
                        )
                    ],
                    assistant_record={
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "call_id": "c1",
                                "name": "explain_plan_reconciliation",
                                "arguments": {"scope": "cash"},
                                "raw_arguments": '{"scope":"cash"}',
                            }
                        ],
                    },
                )
            on_text("比较")
            return StepOutcome(
                text="比较",
                tool_calls=[],
                assistant_record={
                    "role": "assistant",
                    "content": "比较",
                    "tool_calls": [],
                },
            )

    adapter = SimpleAdapter()
    service = AgentService()
    service.bridge = LocalAgentRuntime(
        adapter, WORKBENCH_TOOLS, worker_slots=service.worker_slots
    )
    service._owned.append(service.bridge)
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

    with TestClient(app) as client:
        # Missing owner cookie returns 403
        assert client.post(chat, json=request).status_code == 403
        status_resp = client.get("/api/agent/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["retention"] == "local_session"

        # Missing consent returns 403 CONSENT_REQUIRED
        no_consent = client.post(chat, json={**request, "cloud_consent": False})
        assert no_consent.status_code == 403
        assert no_consent.json()["error"]["code"] == "CONSENT_REQUIRED"

        sent = _parse_sse(client.post(chat, json=request))
        session = sent[0][1]["session_id"]
        assert sent[-1][1]["status"] == "completed"
        assert set(adapter.seen_tools) == {
            "get_workbench_snapshot",
            "inspect_asset",
            "simulate_what_if",
            "explain_plan_reconciliation",
            "get_decision_history",
            "get_portfolio_diagnostics",
            "run_python_analysis",
        }

        # Duplicate request_id returns 409 DUPLICATE_REQUEST with session_id
        dup = client.post(chat, json=request)
        assert dup.status_code == 409 and dup.json()["session_id"] == session

        # Recover replays tool card and text cleanly
        recover = {
            "mode": "recover",
            "session_id": session,
            "request_id": request["request_id"],
        }
        restored = _parse_sse(client.post(chat, json=recover))
        assert [name for name, _ in restored] == [
            "session",
            "tool_result",
            "text_delta",
            "done",
        ]
        assert restored[2][1]["text"] == "比较" and restored[2][1]["op"] == "replace"

        # Cancel on unknown request returns 409 TURN_MISMATCH
        path = f"/api/agent/sessions/{session}"
        assert (
            client.post(f"{path}/cancel", json={"request_id": str(uuid4())}).json()[
                "error"
            ]["code"]
            == "TURN_MISMATCH"
        )
        # Cancel on completed turn returns completed idempotently
        assert (
            client.post(
                f"{path}/cancel", json={"request_id": request["request_id"]}
            ).json()["status"]
            == "completed"
        )
        # Delete clears session cleanly
        deleted = client.delete(path)
        assert deleted.status_code == 200 and deleted.json() == {
            "session_id": session,
            "deleted": True,
        }


def test_local_runtime_cancel_and_failure_do_not_corrupt_history(common_recommendation):
    async def run():
        _, _, _, context, _ = common_recommendation
        blocking = _BlockingAdapter()
        runtime = LocalAgentRuntime(blocking)
        session = agent_routes.SERVICE.by_owner.get(("x", "openai"))
        assert session is None
        from agent.turn import ManagedSession

        session = ManagedSession(provider="openai")
        req_id = uuid4()
        runtime.start(session, req_id, context, "long question")
        await asyncio.wait_for(blocking.started.wait(), timeout=2.0)
        status = await runtime.cancel(session, req_id)
        assert status == "cancelled"
        assert session.active is None
        assert session.history == []

        # Failing adapter emits error and rolls back history
        failing_runtime = LocalAgentRuntime(_FailingAdapter())
        req_id2 = uuid4()
        turn2 = failing_runtime.start(session, req_id2, context, "fail question")
        await turn2.task
        assert turn2.status == "failed"
        assert session.active is None
        assert session.history == []
        errors = [data for name, data in turn2.events if name == "error"]
        assert len(errors) == 1 and errors[0]["code"] == "UPSTREAM_AUTH"

    asyncio.run(run())


def test_agent_status_reports_live_providers_across_restart_and_preserves_session_isolation(
    common_recommendation, monkeypatch
):
    _, _, _, context, _ = common_recommendation

    class SimpleGeminiAdapter:
        provider = "gemini"

        async def close(self):
            return None

        async def stream_step(self, history, *, instructions, tools, on_text):
            on_text("ok")
            return StepOutcome(
                text="ok",
                tool_calls=[],
                assistant_record={
                    "role": "assistant",
                    "content": "ok",
                    "tool_calls": [],
                },
            )

    def make_service():
        svc = AgentService()
        svc.gemini_bridge = LocalAgentRuntime(
            SimpleGeminiAdapter(), WORKBENCH_TOOLS, worker_slots=svc.worker_slots
        )
        svc._owned.append(svc.gemini_bridge)
        return svc

    def make_request(session_id=None):
        return {
            "mode": "send",
            "provider": "gemini",
            "session_id": session_id,
            "request_id": str(uuid4()),
            "message": "Explain my funds",
            "workbench_context": context.model_dump(by_alias=True),
            "cloud_consent": True,
        }

    monkeypatch.setattr(agent_routes, "SERVICE", make_service())

    with TestClient(app) as client_a, TestClient(app) as client_b:
        initial = client_a.get("/api/agent/status")
        assert initial.status_code == 200
        assert initial.headers["x-agent-live-providers"] == ""

        first_turn = _parse_sse(client_a.post("/api/agent/chat", json=make_request()))
        session_1 = first_turn[0][1]["session_id"]
        assert first_turn[-1][1]["status"] == "completed"

        after_turn = client_a.get("/api/agent/status")
        assert after_turn.headers["x-agent-live-providers"] == "gemini"

        # Another client cannot see client_a's live provider or hijack session_1.
        other_status = client_b.get("/api/agent/status")
        assert other_status.headers["x-agent-live-providers"] == ""
        hijack = client_b.post("/api/agent/chat", json=make_request(session_1))
        assert hijack.status_code == 404
        assert hijack.json()["error"]["code"] == "SESSION_NOT_FOUND"

        # Simulate backend process restart (fresh signing key + empty in-memory sessions).
        monkeypatch.setattr(agent_routes, "SERVICE", make_service())

        restarted_status = client_a.get("/api/agent/status")
        assert restarted_status.status_code == 200
        assert restarted_status.headers["x-agent-live-providers"] == ""

        # Explicit stale session_id still returns 404 SESSION_NOT_FOUND per API contract.
        stale = client_a.post("/api/agent/chat", json=make_request(session_1))
        assert stale.status_code == 404
        assert stale.json()["error"]["code"] == "SESSION_NOT_FOUND"

        # Fresh session_id=None succeeds cleanly and reports gemini live again.
        second_turn = _parse_sse(client_a.post("/api/agent/chat", json=make_request()))
        session_2 = second_turn[0][1]["session_id"]
        assert session_2 != session_1
        assert second_turn[-1][1]["status"] == "completed"
        assert (
            client_a.get("/api/agent/status").headers["x-agent-live-providers"]
            == "gemini"
        )
