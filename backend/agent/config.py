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
    def from_environment(cls) -> "AgentConfig":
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
