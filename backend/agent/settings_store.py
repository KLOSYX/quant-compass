"""Local-only JSON persistence for workbench assistant provider settings."""

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from agent.turn import BridgeError

PROVIDERS = ("gemini", "openai")
DEFAULT_MODELS = {
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4.1-mini",
}
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS_FILE = ROOT / "backend" / "data" / "agent_settings.json"


def settings_path() -> Path:
    override = os.environ.get("QUANT_COMPASS_AGENT_SETTINGS_PATH", "").strip()
    return Path(override) if override else DEFAULT_SETTINGS_FILE


def mask_api_key(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) <= 8:
        return "••••" + text[-2:] if len(text) > 2 else "••••"
    return f"{text[:4]}••••{text[-4:]}"


def _clean_base_url(value: str | None) -> str | None:
    text = (value or "").strip().rstrip("/")
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise BridgeError("BAD_REQUEST", "Base URL must use http:// or https://.")
    return text


def _empty_settings() -> dict:
    return {
        "default_provider": "gemini",
        "providers": {
            name: {
                "api_key": None,
                "model": None,
                "base_url": None,
                "use_system_proxy": False,
            }
            for name in PROVIDERS
        },
    }


def _normalize_provider_entry(raw: object) -> dict:
    item = raw if isinstance(raw, dict) else {}
    api_key = str(item.get("api_key") or "").strip() or None
    model = str(item.get("model") or "").strip() or None
    base_url = _clean_base_url(item.get("base_url")) if item.get("base_url") else None
    use_proxy = bool(item.get("use_system_proxy", False))
    return {
        "api_key": api_key,
        "model": model,
        "base_url": base_url,
        "use_system_proxy": use_proxy,
    }


def load_settings() -> dict:
    path = settings_path()
    if not path.is_file():
        return _empty_settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_settings()
    if not isinstance(raw, dict):
        return _empty_settings()
    default_provider = raw.get("default_provider")
    if default_provider not in (*PROVIDERS, None):
        default_provider = "gemini"
    raw_providers = (
        raw.get("providers") if isinstance(raw.get("providers"), dict) else {}
    )
    providers = {}
    for name in PROVIDERS:
        try:
            providers[name] = _normalize_provider_entry(raw_providers.get(name))
        except BridgeError:
            entry = dict(_empty_settings()["providers"][name])
            providers[name] = entry
    return {"default_provider": default_provider, "providers": providers}


def update_settings(patch: dict) -> dict:
    current = load_settings()
    if "default_provider" in patch:
        default_provider = patch["default_provider"]
        if default_provider not in (*PROVIDERS, None):
            raise BridgeError("BAD_REQUEST", "Unsupported default provider.")
        current["default_provider"] = default_provider
    providers_patch = patch.get("providers") or {}
    for name, item in providers_patch.items():
        if name not in PROVIDERS or not isinstance(item, dict):
            raise BridgeError("BAD_REQUEST", f"Unsupported provider settings: {name}")
        entry = dict(current["providers"][name])
        if item.get("clear_api_key"):
            entry["api_key"] = None
        elif item.get("api_key") is not None:
            cleaned_key = str(item["api_key"]).strip()
            if cleaned_key:
                entry["api_key"] = cleaned_key
        if "model" in item and item["model"] is not None:
            entry["model"] = str(item["model"]).strip() or None
        if "base_url" in item:
            entry["base_url"] = _clean_base_url(item["base_url"])
        if "use_system_proxy" in item and item["use_system_proxy"] is not None:
            entry["use_system_proxy"] = bool(item["use_system_proxy"])
        current["providers"][name] = entry

    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".agent_settings_", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(current, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return current
