import os
import asyncio

import pytest
from fastapi.testclient import TestClient

from agent import codex_client
from agent.codex_client import BrowserLogin
from agent.service import AgentService
from api import agent_routes
from main import app


@pytest.mark.skipif(not os.getenv("QC_TEST_CODEX"), reason="requires Codex CLI")
def test_real_browser_login_start_and_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_client, "home", lambda: tmp_path)

    async def check():
        login = BrowserLogin()
        try:
            response = await login.start("owner")
            assert response["state"] == "waiting"
            assert response["auth_url"].startswith("https://auth.openai.com/")
        finally:
            await login.close()
        assert login.state == "cancelled"
        assert not login.busy and not (tmp_path / "auth.json").exists()

    asyncio.run(check())


@pytest.mark.parametrize(
    "case", ["completed", "cancelled", "failed", "unsafe", "expired"]
)
def test_browser_login_routes(case, monkeypatch):
    service = AgentService()
    monkeypatch.setattr(agent_routes, "SERVICE", service)
    monkeypatch.setattr(codex_client, "executable", lambda: "fake")
    monkeypatch.setattr(
        codex_client,
        "status",
        lambda: {"enabled": True, "configured": case == "completed"},
    )
    released = []

    class Fake:
        def __init__(self, slots):
            pass

        async def start(self, *, login_only):
            assert login_only

        async def rpc(self, method, params):
            assert (method, params) == ("account/login/start", {"type": "chatgpt"})
            return dict(
                type="chatgpt",
                authUrl="https://auth.openai.com.evil.test/"
                if case == "unsafe"
                else "https://auth.openai.com/oauth/authorize?state=example",
                loginId="private-id",
            )

        async def read(self):
            while not released:
                await asyncio.sleep(0.002)
            if case == "expired":
                raise TimeoutError()
            return dict(
                method="account/login/completed",
                params=dict(
                    loginId="private-id",
                    success=case == "completed",
                    error="private error",
                ),
            )

        async def close(self):
            released.append("closed")

    monkeypatch.setattr(codex_client, "CodexClient", Fake)
    path = "/api/agent/login"
    with TestClient(
        app, base_url="http://127.0.0.1:8666", client=("127.0.0.1", 4321)
    ) as client:
        assert client.post(path, json={}).status_code == 403
        client.get("/api/agent/status")
        assert (
            client.post(
                path, json={}, headers={"Origin": "https://evil.test"}
            ).status_code
            == 403
        )
        assert client.post(path, json={"token": "secret"}).status_code == 422
        start = client.post(path, json={})
        if case == "unsafe":
            assert start.status_code == 502 and "evil.test" not in start.text
            return
        assert start.status_code == 200 and "private-id" not in start.text
        assert start.headers["cache-control"] == "no-store"
        identifier = start.json()["id"]
        assert client.get("/api/agent/status").json()["pending_login"] == identifier
        poll = f"{path}/{identifier}"
        assert client.post(path, json={}).json()["id"] == identifier
        cookies = client.cookies
        saved = dict(cookies)
        cookies.clear()
        client.get("/api/agent/status")
        assert client.get(poll).status_code == 404
        assert client.delete(poll).status_code == 404
        cookies.clear()
        cookies.update(saved)
        if case == "cancelled":
            result = client.delete(poll)
        else:
            released.append("go")
            for _ in range(100):
                result = client.get(poll)
                if result.json()["state"] != "waiting":
                    break
        assert result.json() == {"id": identifier, "state": case, "auth_url": None}
        assert "closed" in released
