"""Local deployment configuration for the managed workspace assistant."""

import os
from dataclasses import dataclass, field

from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from agent.settings_store import DEFAULT_MODELS, load_settings, mask_api_key


@dataclass(frozen=True)
class AgentConfig:
    model: str | None
    api_key: str | None = field(repr=False)
    base_url: str | None = None
    use_system_proxy: bool = False
    key_source: str = "none"
    api_key_masked: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.model and self.api_key)

    @classmethod
    def from_environment(cls, provider="gemini") -> "AgentConfig":
        stored = load_settings()["providers"].get(provider, {})
        local_key = (stored.get("api_key") or "").strip() or None
        local_model = (stored.get("model") or "").strip() or None
        base_url = (stored.get("base_url") or "").strip() or None
        use_proxy = bool(stored.get("use_system_proxy", False))
        if provider == "gemini":
            env_model = os.environ.get("QUANT_COMPASS_GEMINI_MODEL", "").strip() or None
            env_key = os.environ.get("GEMINI_API_KEY", "").strip() or None
        else:
            env_model = os.environ.get("QUANT_COMPASS_AGENT_MODEL", "").strip() or None
            env_key = os.environ.get("OPENAI_API_KEY", "").strip() or None
        if local_key:
            api_key = local_key
            key_source = "local"
            model = local_model or env_model or DEFAULT_MODELS[provider]
        elif env_key:
            api_key = env_key
            key_source = "env"
            model = local_model or env_model
        else:
            api_key = None
            key_source = "none"
            model = local_model or env_model
        return cls(
            model=model,
            api_key=api_key,
            base_url=base_url,
            use_system_proxy=use_proxy,
            key_source=key_source,
            api_key_masked=mask_api_key(api_key),
        )

    def client(self) -> AsyncOpenAI:
        if not self.configured:
            raise ValueError("The workbench agent is not configured")
        base_url = self.base_url or "https://api.openai.com/v1"
        if not base_url.rstrip("/").endswith("/v1") and self.base_url:
            base_url = base_url.rstrip("/") + "/v1"
        return AsyncOpenAI(
            api_key=self.api_key,
            base_url=base_url,
            http_client=DefaultAsyncHttpxClient(trust_env=self.use_system_proxy),
            max_retries=0,
            timeout=90.0,
        )


def provider_status():
    stored = load_settings()
    providers = {}
    for name, retention in (
        ("gemini", "gemini_stored_interactions"),
        ("openai", "openai_hosted_session"),
    ):
        config = AgentConfig.from_environment(name)
        providers[name] = dict(
            configured=config.configured,
            model=config.model,
            retention=retention,
            base_url=config.base_url,
            use_system_proxy=config.use_system_proxy,
            api_key_masked=config.api_key_masked,
            key_source=config.key_source,
            default_model=DEFAULT_MODELS[name],
        )
    env_default = os.environ.get("QUANT_COMPASS_AGENT_DEFAULT_PROVIDER")
    if env_default is not None:
        default = (
            env_default
            if env_default in providers and providers[env_default]["configured"]
            else None
        )
    else:
        preferred = stored.get("default_provider")
        if preferred in providers and providers[preferred]["configured"]:
            default = preferred
        else:
            default = next(
                (name for name, info in providers.items() if info["configured"]), None
            )
    return dict(
        enabled=True,
        **{k: providers["openai"][k] for k in ("configured", "model", "retention")},
        default_provider=default,
        providers=providers,
    )
