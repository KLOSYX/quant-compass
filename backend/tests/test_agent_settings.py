import json


from agent.config import AgentConfig, provider_status
from agent.settings_store import load_settings, mask_api_key, update_settings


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
