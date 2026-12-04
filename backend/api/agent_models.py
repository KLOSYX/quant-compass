"""Agent HTTP contracts. UUIDs arrive as JSON strings."""

from typing import Annotated, Literal
from uuid import UUID
from pydantic import BeforeValidator, Field, field_validator
from agent.workbench_context import StrictModel, WorkbenchContext


def _uuid(value):
    if isinstance(value, UUID):
        return value
    if type(value) is not str:
        raise ValueError("Expected a UUID")
    return UUID(value)


LocalID = Annotated[UUID, BeforeValidator(_uuid)]


class SendMessage(StrictModel):
    mode: Literal["send"]
    provider: Literal["openai", "gemini"] = "openai"
    session_id: LocalID | None
    message: Annotated[str, Field(min_length=1, max_length=4000)]
    request_id: LocalID
    workbench_context: WorkbenchContext
    cloud_consent: bool

    @field_validator("message", mode="before")
    @classmethod
    def trim_message(cls, value):
        return value.strip() if isinstance(value, str) else value


class RecoverMessage(StrictModel):
    mode: Literal["recover"]
    session_id: LocalID
    request_id: LocalID


class CancelRequest(StrictModel):
    request_id: LocalID


class ProviderStatus(StrictModel):
    configured: bool
    model: str | None
    retention: Literal["openai_hosted_session", "gemini_stored_interactions"]
    base_url: str | None = None
    use_system_proxy: bool = False
    api_key_masked: str | None = None
    key_source: Literal["local", "env", "none"] = "none"
    default_model: str = ""


class ProviderSettingsPatch(StrictModel):
    api_key: Annotated[str, Field(max_length=512)] | None = None
    clear_api_key: bool = False
    model: Annotated[str, Field(max_length=160)] | None = None
    base_url: Annotated[str, Field(max_length=320)] | None = None
    use_system_proxy: bool | None = None


class ProvidersSettingsPatch(StrictModel):
    gemini: ProviderSettingsPatch | None = None
    openai: ProviderSettingsPatch | None = None


class AgentSettingsUpdate(StrictModel):
    default_provider: Literal["gemini", "openai"] | None = None
    providers: ProvidersSettingsPatch = ProvidersSettingsPatch()


class AgentTestRequest(StrictModel):
    provider: Literal["gemini", "openai"] = "gemini"


class AgentTestResult(StrictModel):
    ok: bool
    provider: Literal["gemini", "openai"]
    model: str | None = None
    latency_ms: int | None = None
    detail: str


class Providers(StrictModel):
    openai: ProviderStatus
    gemini: ProviderStatus


class AgentStatus(StrictModel):
    providers: Providers
    default_provider: Literal["openai", "gemini"] | None
    enabled: bool
    configured: bool
    model: str | None
    retention: Literal["openai_hosted_session"]


class CancelStatus(StrictModel):
    session_id: LocalID
    request_id: LocalID
    status: Literal["cancelled", "completed", "failed", "cancelling"]


class DeleteStatus(StrictModel):
    session_id: LocalID
    deleted: Literal[True]


class ErrorDetail(StrictModel):
    code: str
    message: str
    retryable: bool


class AgentError(StrictModel):
    error: ErrorDetail
    session_id: LocalID | None = None
