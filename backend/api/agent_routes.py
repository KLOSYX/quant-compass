"""Local-only Agent HTTP models, bounded JSON route guard, and SSE v1 endpoints."""

from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BeforeValidator, Field, field_validator

from agent.codex_client import ModelCatalog, status as codex_status
from agent.service import AgentService, event_stream
from agent.workbench_context import BridgeError, StrictModel, WorkbenchContext
from api.guards import LOCAL_ORIGINS, allowed_origin, read_bounded_json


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


COOKIE = "quant_compass_agent_owner"
BODY_LIMIT = 64 * 1024
SERVICE = AgentService()
HTTP_ERRORS = {
    "BAD_REQUEST": 400,
    "CONSENT_REQUIRED": 403,
    "ORIGIN_FORBIDDEN": 403,
    "SESSION_NOT_FOUND": 404,
    "TURN_NOT_FOUND": 404,
    "TURN_ACTIVE": 409,
    "TURN_MISMATCH": 409,
    "DUPLICATE_REQUEST": 409,
    "BODY_TOO_LARGE": 413,
    "UNSUPPORTED_MEDIA_TYPE": 415,
    "INVALID_INPUT": 422,
    "CAPACITY_EXCEEDED": 429,
    "UPSTREAM_ERROR": 502,
    "UPSTREAM_AUTH": 502,
    "AGENT_UNAVAILABLE": 503,
    "UPSTREAM_LIMIT": 503,
    "UPSTREAM_TIMEOUT": 504,
}
HTTP_STATUS_DESCRIPTIONS = {413: "Content Too Large", 422: "Unprocessable Content"}


async def check_request(request):
    if (origin := request.headers.get("origin")) is not None and not allowed_origin(
        request, origin, LOCAL_ORIGINS
    ):
        raise BridgeError(
            "ORIGIN_FORBIDDEN", "This origin is outside the local workbench."
        )
    if request.method not in {"POST", "PUT", "DELETE"}:
        return
    if (
        request.method in {"POST", "PUT"}
        and request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        raise BridgeError("UNSUPPORTED_MEDIA_TYPE", "Use application/json.")
    _, err = await read_bounded_json(
        request, max_bytes=BODY_LIMIT, reject_duplicates=True
    )
    if err == "BODY_TOO_LARGE":
        raise BridgeError("BODY_TOO_LARGE", "The request exceeds 64 KiB.")
    if err == "BAD_REQUEST":
        raise BridgeError(
            "BAD_REQUEST",
            "Deletion accepts an empty body."
            if request.method == "DELETE"
            else "Invalid UTF-8 JSON.",
        )


def failure(error):
    payload = {"error": error.details()}
    if getattr(error, "session_id", None):
        payload["session_id"] = str(error.session_id)
    return JSONResponse(
        payload,
        status_code=HTTP_ERRORS[error.code],
        headers={"Cache-Control": "no-store"},
    )


class LocalAgentRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def run(request):
            try:
                await check_request(request)
                return await handler(request)
            except RequestValidationError as exc:
                fields = set(SendMessage.model_fields) | set(
                    RecoverMessage.model_fields
                )
                locs = [
                    ".".join(str(k) for k in err["loc"] if k in fields)
                    for err in exc.errors()[:3]
                ]
                return failure(
                    BridgeError(
                        "INVALID_INPUT",
                        "Invalid field: " + ", ".join(filter(None, locs)),
                    )
                )
            except BridgeError as exc:
                return failure(exc)

        return run


@asynccontextmanager
async def lifespan(app):
    SERVICE.lifespan_users += 1
    try:
        yield
    finally:
        SERVICE.lifespan_users -= 1
        if not SERVICE.lifespan_users:
            await SERVICE.close()


router = APIRouter(
    lifespan=lifespan,
    prefix="/agent",
    route_class=LocalAgentRoute,
    responses={
        c: {
            "model": AgentError,
            **(
                {"description": HTTP_STATUS_DESCRIPTIONS[c]}
                if c in HTTP_STATUS_DESCRIPTIONS
                else {}
            ),
        }
        for c in sorted(set(HTTP_ERRORS.values()))
    },
)


def owner(request):
    return SERVICE.owner(request.cookies.get(COOKIE))


def login_owner(request, response):
    response.headers["Cache-Control"] = "no-store"
    identity = owner(request)
    if (
        not identity
        or request.url.hostname not in {"127.0.0.1", "localhost"}
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
    ):
        raise BridgeError("ORIGIN_FORBIDDEN", "Use the local workbench.")
    return identity


@router.get("/status", response_model=AgentStatus)
async def status(request: Request, response: Response):
    identity = owner(request)
    if not identity:
        response.set_cookie(
            COOKIE,
            SERVICE.issue_owner(),
            httponly=True,
            samesite="strict",
            path="/api/agent",
        )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Agent-Live-Providers"] = (
        "codex" if identity in SERVICE.by_owner else ""
    )
    info = codex_status()
    models = (
        await SERVICE.catalog.load()
        if info["configured"] and SERVICE.login.state not in {"starting", "waiting"}
        else []
    )
    return AgentStatus(
        **info, models=models, pending_login=SERVICE.login.pending(identity)
    )


@router.post("/login", response_model=LoginStatus)
async def login(payload: LoginRequest, request: Request, response: Response):
    identity = login_owner(request, response)
    if SERVICE.by_owner:
        raise BridgeError("TURN_ACTIVE", "Clear conversations before signing in again.")
    SERVICE.catalog = ModelCatalog()
    return await SERVICE.login.start(identity)


@router.get("/login/{identifier}", response_model=LoginStatus)
async def login_status(identifier: UUID, request: Request, response: Response):
    return SERVICE.login.check(login_owner(request, response), identifier)


@router.delete("/login/{identifier}", response_model=LoginStatus)
async def cancel_login(identifier: UUID, request: Request, response: Response):
    identity = login_owner(request, response)
    SERVICE.login.check(identity, identifier)
    await SERVICE.login.close()
    return SERVICE.login.check(identity, identifier)


@router.post(
    "/chat",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def chat(
    request: Request,
    payload: Annotated[SendMessage | RecoverMessage, Body(discriminator="mode")],
):
    identity = owner(request)
    if isinstance(payload, SendMessage):
        if not payload.cloud_consent:
            raise BridgeError(
                "CONSENT_REQUIRED", "Consent to a hosted session is required."
            )
        session, turn = SERVICE.send(identity, payload)
    else:
        session = SERVICE.session(identity, payload.session_id)
        turn = SERVICE.recover(session, payload.request_id)
    return StreamingResponse(
        event_stream(session, turn, payload.mode),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/sessions/{session_id}/cancel",
    response_model=CancelStatus,
    responses={202: {"model": CancelStatus}},
)
async def cancel(
    session_id: UUID, payload: CancelRequest, request: Request, response: Response
):
    session = SERVICE.session(owner(request), session_id)
    state = await SERVICE.cancel(session, payload.request_id)
    response.status_code = 202 if state == "cancelling" else 200
    return CancelStatus(
        session_id=session_id, request_id=payload.request_id, status=state
    )


@router.delete("/sessions/{session_id}", response_model=DeleteStatus)
async def delete(session_id: UUID, request: Request):
    identity = owner(request)
    await SERVICE.delete(identity, SERVICE.session(identity, session_id))
    return DeleteStatus(session_id=session_id, deleted=True)
