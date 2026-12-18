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
    provider: Literal["codex"]
    session_id: LocalID | None
    message: Annotated[str, Field(min_length=1, max_length=4000)]
    request_id: LocalID
    workbench_context: WorkbenchContext
    cloud_consent: bool
    model: str | None = Field(default=None, min_length=1, max_length=160)
    effort: str | None = Field(default=None, min_length=1, max_length=64)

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


class LoginRequest(StrictModel):
    pass


class LoginStatus(StrictModel):
    id: LocalID
    state: Literal["waiting", "completed", "failed", "expired", "cancelled"]
    auth_url: str | None


class CodexModel(StrictModel):
    model: str
    label: str
    efforts: list[str]
    default_effort: str | None
    is_default: bool


class AgentStatus(StrictModel):
    models: list[CodexModel] = Field(default_factory=list)
    pending_login: LocalID | None = None
    provider: Literal["codex"] = "codex"
    enabled: bool
    configured: bool
    retention: Literal["local_session"] = "local_session"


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
