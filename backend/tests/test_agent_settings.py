import json

from agent.holdings_import_ai import AgentConfig


def test_holdings_import_ai_config_reads_env_and_local_settings_fallback(
    tmp_path, monkeypatch
):
    settings_file = tmp_path / "nested" / "agent_settings.json"
    monkeypatch.setenv("QUANT_COMPASS_AGENT_SETTINGS_PATH", str(settings_file))
    for var in (
        "GEMINI_API_KEY",
        "QUANT_COMPASS_GEMINI_MODEL",
        "QUANT_COMPASS_GEMINI_BASE_URL",
        "OPENAI_API_KEY",
        "QUANT_COMPASS_AGENT_MODEL",
        "QUANT_COMPASS_OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    empty = AgentConfig.from_environment("gemini")
    assert empty.configured is False
    assert empty.model == "gemini-2.5-flash"

    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(
        json.dumps(
            {
                "providers": {
                    "gemini": {
                        "api_key": "AIzaSy-local-file-key-9876",
                        "model": "gemini-2.5-pro",
                        "base_url": "https://proxy.example.com/",
                        "use_system_proxy": True,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    from_file = AgentConfig.from_environment("gemini")
    assert from_file.configured is True
    assert from_file.api_key == "AIzaSy-local-file-key-9876"
    assert from_file.model == "gemini-2.5-pro"
    assert from_file.base_url == "https://proxy.example.com"
    assert from_file.use_system_proxy is True
    assert "AIzaSy-local-file-key-9876" not in repr(from_file)

    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSy-env-override-1234")
    monkeypatch.setenv("QUANT_COMPASS_GEMINI_MODEL", "gemini-2.5-flash")
    from_env = AgentConfig.from_environment("gemini")
    assert from_env.configured is True
    assert from_env.api_key == "AIzaSy-env-override-1234"
    assert from_env.model == "gemini-2.5-flash"
