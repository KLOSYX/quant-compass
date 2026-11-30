"""Local deployment configuration for the managed workspace assistant."""

import os
from dataclasses import dataclass, field

from openai import AsyncOpenAI


@dataclass(frozen=True)
class AgentConfig:
    model: str | None
    api_key: str | None = field(repr=False)

    @property
    def configured(self) -> bool:
        return bool(self.model and self.api_key)

    @classmethod
    def from_environment(cls, provider="openai") -> "AgentConfig":
        if provider == "gemini":
            return cls(
                os.environ.get("QUANT_COMPASS_GEMINI_MODEL", "").strip() or None,
                os.environ.get("GEMINI_API_KEY", "").strip() or None,
            )
        return cls(
            model=os.environ.get("QUANT_COMPASS_AGENT_MODEL", "").strip() or None,
            api_key=os.environ.get("OPENAI_API_KEY", "").strip() or None,
        )

    def client(self) -> AsyncOpenAI:
        if not self.configured:
            raise ValueError("The workbench agent is not configured")
        return AsyncOpenAI(
            api_key=self.api_key,
            base_url="https://api.openai.com/v1",
            max_retries=0,
            timeout=90.0,
        )


def provider_status():
    providers = {}
    for name, retention in (
        ("openai", "openai_hosted_session"),
        ("gemini", "gemini_stored_interactions"),
    ):
        config = AgentConfig.from_environment(name)
        providers[name] = dict(
            configured=config.configured, model=config.model, retention=retention
        )
    default = os.environ.get("QUANT_COMPASS_AGENT_DEFAULT_PROVIDER")
    if default is None:
        default = next(
            (name for name, info in providers.items() if info["configured"]), None
        )
    elif default not in providers or not providers[default]["configured"]:
        default = None
    return dict(
        enabled=True,
        **providers["openai"],
        default_provider=default,
        providers=providers,
    )
