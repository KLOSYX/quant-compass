"""Tests for local agent HTTP routes, SSE recovery, cancellation, and error isolation."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from agent import service as services
from agent.codex_client import CodexClient
from agent.analysis_tools import WORKBENCH_TOOLS
from agent.service import AgentService
from agent.workbench_context import BridgeError
from api import agent_routes
from main import app
from tests import agent_fixtures

common_recommendation = agent_fixtures.common_recommendation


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

    class Synthetic(CodexClient):
        async def run(self, turn, message):
            turn.emit("codex", model="fixture", effort="high")
            self.mcp.turn = turn
            await self.mcp.call("explain_plan_reconciliation", {"scope": "cash"})
            turn.publish_text(0, 0, "比较", replace=False)
            turn.emit("codex", model="fixture", effort="high", tokens=99)

    monkeypatch.setattr(services, "CodexClient", Synthetic)
    monkeypatch.setattr(services, "status", lambda: dict(configured=True))
    service = AgentService()
    monkeypatch.setattr(agent_routes, "SERVICE", service)

    chat = "/api/agent/chat"
    request = {
        "mode": "send",
        "provider": "codex",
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

        assert (
            client.post(chat, json={**request, "provider": "gemini"}).status_code == 422
        )
        assert (
            client.post(
                chat, json={**request, "model": "unlisted", "effort": "high"}
            ).status_code
            == 422
        )
        sent = _parse_sse(client.post(chat, json=request))
        session = sent[0][1]["session_id"]
        assert sent[-1][1]["status"] == "completed"
        assert {t.name for t in WORKBENCH_TOOLS} == {
            "get_workbench_snapshot",
            "inspect_asset",
            "simulate_what_if",
            "explain_plan_reconciliation",
            "get_decision_history",
            "get_portfolio_diagnostics",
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
            "codex",
            "tool_result",
            "text_delta",
            "done",
        ]
        assert restored[1][1]["tokens"] == 99
        assert restored[3][1]["text"] == "比较" and restored[3][1]["op"] == "replace"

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


def test_cancel_failure_and_session_isolation(common_recommendation, monkeypatch):
    from types import SimpleNamespace
    import pytest

    class Blocking(CodexClient):
        async def run(self, turn, message):
            if message == "fail":
                raise RuntimeError("private detail")
            await asyncio.Event().wait()

    monkeypatch.setattr(services, "CodexClient", Blocking)
    monkeypatch.setattr(services, "status", lambda: dict(configured=True))

    async def check():
        service = AgentService()
        payload = SimpleNamespace(
            request_id=uuid4(),
            session_id=None,
            workbench_context=common_recommendation[3],
            message="wait",
            model=None,
            effort=None,
        )
        session, turn = service.send("owner", payload)
        await asyncio.sleep(0)
        with pytest.raises(BridgeError):
            service.session("other", session.session_id)
        assert await service.cancel(session, turn.request_id) == "cancelled"
        payload.session_id = session.session_id
        payload.request_id = uuid4()
        payload.message = "fail"
        _, turn = service.send("owner", payload)
        await turn.task
        assert [e for e, _ in turn.events] == ["error", "done"]
        assert "private detail" not in str(turn.events)
        await service.close()

    asyncio.run(check())
