import pytest


@pytest.fixture(autouse=True)
def _isolate_agent_settings(monkeypatch, tmp_path):
    """Ensure backend tests never touch the developer's local agent_settings.json."""
    monkeypatch.setenv(
        "QUANT_COMPASS_AGENT_SETTINGS_PATH",
        str(tmp_path / "agent_settings.json"),
    )
