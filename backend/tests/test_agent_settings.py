import json
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from agent.config import AgentConfig, provider_status
from agent.service import AgentService
from agent.settings_store import load_settings, mask_api_key, update_settings
from api import agent_routes
from main import app


def test_settings_store_persists_masks_and_clears_keys(tmp_path, monkeypatch):
    settings_file = tmp_path / "nested" / "agent_settings.json"
    monkeypatch.setenv("QUANT_COMPASS_AGENT_SETTINGS_PATH", str(settings_file))
    for var in (
        "GEMINI_API_KEY",
        "QUANT_COMPASS_GEMINI_MODEL",
        "OPENAI_API_KEY",
        "QUANT_COMPASS_AGENT_MODEL",
        "QUANT_COMPASS_AGENT_DEFAULT_PROVIDER",
    ):
        monkeypatch.delenv(var, raising=False)

    initial = provider_status()
    assert initial["default_provider"] is None
    assert initial["providers"]["gemini"]["default_model"] == "gemini-2.5-flash"
    assert initial["providers"]["gemini"]["key_source"] == "none"

    saved = update_settings(
        {
            "default_provider": "gemini",
            "providers": {
                "gemini": {
                    "api_key": "AIzaSy-very-secret-test-key-9876",
                    "model": "gemini-2.5-pro",
                    "base_url": "https://proxy.example.com/",
                    "use_system_proxy": True,
                }
            },
        }
    )
    assert saved["providers"]["gemini"]["base_url"] == "https://proxy.example.com"
    assert settings_file.is_file()

    # Subsequent update omitting api_key preserves existing local key.
    update_settings(
        {
            "providers": {
                "gemini": {"model": "gemini-2.5-flash", "use_system_proxy": False}
            }
        }
    )
    assert (
        load_settings()["providers"]["gemini"]["api_key"]
        == "AIzaSy-very-secret-test-key-9876"
    )

    cfg = AgentConfig.from_environment("gemini")
    assert cfg.configured is True
    assert cfg.model == "gemini-2.5-flash"
    assert cfg.base_url == "https://proxy.example.com"
    assert cfg.use_system_proxy is False
    assert cfg.key_source == "local"
    assert cfg.api_key_masked == mask_api_key("AIzaSy-very-secret-test-key-9876")

    status = provider_status()
    assert status["default_provider"] == "gemini"
    assert status["providers"]["gemini"]["api_key_masked"] == "AIza••••9876"
    assert "very-secret" not in json.dumps(status)

    update_settings({"providers": {"gemini": {"clear_api_key": True}}})
    assert AgentConfig.from_environment("gemini").configured is False


def test_http_put_settings_resets_bridges_and_guards_active_turns(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(
        "QUANT_COMPASS_AGENT_SETTINGS_PATH", str(tmp_path / "agent_settings.json")
    )
    for var in (
        "GEMINI_API_KEY",
        "QUANT_COMPASS_GEMINI_MODEL",
        "OPENAI_API_KEY",
        "QUANT_COMPASS_AGENT_MODEL",
        "QUANT_COMPASS_AGENT_DEFAULT_PROVIDER",
    ):
        monkeypatch.delenv(var, raising=False)

    service = AgentService()
    monkeypatch.setattr(agent_routes, "SERVICE", service)

    with TestClient(app) as client:
        assert (
            client.put(
                "/api/agent/settings",
                json={"providers": {"gemini": {"base_url": "ftp://invalid"}}},
            ).status_code
            == 400
        )
        assert (
            client.put(
                "/api/agent/settings",
                headers={"Origin": "https://evil.example"},
                json={"default_provider": "gemini"},
            ).status_code
            == 403
        )
    with TestClient(app, base_url="http://127.0.0.1:11761") as custom_port:
        assert (
            custom_port.put(
                "/api/agent/settings",
                headers={"Origin": "http://127.0.0.1:9999"},
                json={"default_provider": "gemini"},
            ).status_code
            == 403
        )
        assert (
            custom_port.put(
                "/api/agent/settings",
                headers={"Origin": "http://127.0.0.1:11761"},
                json={"default_provider": "gemini"},
            ).status_code
            == 200
        )

        res = client.put(
            "/api/agent/settings",
            json={
                "default_provider": "gemini",
                "providers": {
                    "gemini": {
                        "api_key": "AIzaSySecret1234",
                        "model": "gemini-2.5-flash",
                        "base_url": "https://gw.local/gemini",
                        "use_system_proxy": True,
                    }
                },
            },
        )
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-store"
        body = res.json()
        assert body["default_provider"] == "gemini"
        assert body["providers"]["gemini"]["configured"] is True
        assert body["providers"]["gemini"]["api_key_masked"] == "AIza••••1234"
        assert body["providers"]["gemini"]["key_source"] == "local"
        assert "Secret1234" not in res.text

        # Active turn blocks bridge reset with 409 TURN_ACTIVE.
        service.by_owner[("owner", "gemini")] = SimpleNamespace(
            active=object(), deleting=False, delete_attempted=False, turns={}
        )
        blocked = client.put(
            "/api/agent/settings",
            json={"default_provider": "openai"},
        )
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "TURN_ACTIVE"
        service.by_owner.clear()


def test_connection_probe_routes_with_custom_base_url_and_handles_auth_failures(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(
        "QUANT_COMPASS_AGENT_SETTINGS_PATH", str(tmp_path / "agent_settings.json")
    )
    update_settings(
        {
            "default_provider": "gemini",
            "providers": {
                "gemini": {
                    "api_key": "AIzaTestKey5678",
                    "model": "gemini-2.5-flash",
                    "base_url": "https://custom-gem.example",
                },
                "openai": {
                    "api_key": "sk-test-openai-9999",
                    "model": "gpt-4.1-mini",
                    "base_url": "https://custom-oa.example",
                },
            },
        }
    )

    seen = []

    async def mock_handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), dict(request.headers)))
        if "custom-gem.example" in str(request.url):
            return httpx.Response(200, json={"name": "models/gemini-2.5-flash"})
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    service = AgentService()
    transport = httpx.MockTransport(mock_handler)

    import asyncio

    gem = asyncio.run(service.test_connection("gemini", transport=transport))
    oa = asyncio.run(service.test_connection("openai", transport=transport))
    assert (
        gem["ok"] is True
        and gem["detail"] == "ok"
        and gem["model"] == "gemini-2.5-flash"
    )
    assert oa["ok"] is False and oa["detail"] == "auth_failed"
    assert seen[0][0] == "https://custom-gem.example/v1beta/models/gemini-2.5-flash"
    assert seen[0][1]["x-goog-api-key"] == "AIzaTestKey5678"
    assert seen[1][0] == "https://custom-oa.example/v1/models/gpt-4.1-mini"
    assert seen[1][1]["authorization"] == "Bearer sk-test-openai-9999"

    monkeypatch.setattr(agent_routes, "SERVICE", service)
    monkeypatch.setattr(
        service,
        "test_connection",
        lambda provider: _async_val(
            {
                "ok": True,
                "provider": provider,
                "model": "gemini-2.5-flash",
                "latency_ms": 12,
                "detail": "ok",
            }
        ),
    )
    with TestClient(app) as client:
        resp = client.post("/api/agent/test", json={"provider": "gemini"})
        assert resp.status_code == 200 and resp.json()["ok"] is True


async def _async_val(val):
    return val
