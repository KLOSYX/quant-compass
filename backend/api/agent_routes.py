"""Local-only Agent endpoints with bounded request parsing and SSE v1."""

import json
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import urlparse
from uuid import UUID
from fastapi import APIRouter, Body, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from openai import APIError

from agent.bridge import upstream_error
from agent.config import provider_status
from agent.service import AgentService, event_stream
from agent.settings_store import update_settings
from agent.turn import BridgeError
from api.agent_models import (
    AgentError,
    AgentSettingsUpdate,
    AgentStatus,
    AgentTestRequest,
    AgentTestResult,
    CancelRequest,
    CancelStatus,
    DeleteStatus,
    RecoverMessage,
    SendMessage,
)

LOCAL_ORIGINS = [
    f"http://{host}:{port}"
    for host in ("localhost", "127.0.0.1")
    for port in (3000, 8666)
]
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
    "PROVIDER_MISMATCH": 409,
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


def _json_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate key")
    return obj


def _invalid_json(_):
    raise ValueError("Invalid JSON number")


def _allowed_origin(request: Request, origin: str) -> bool:
    if origin in LOCAL_ORIGINS:
        return True
    parsed = urlparse(origin)
    return (
        parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1"}
        and origin == str(request.base_url).rstrip("/")
    )


async def check_request(request):
    origin = request.headers.get("origin")
    if origin is not None and not _allowed_origin(request, origin):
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
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > BODY_LIMIT:
            raise BridgeError("BODY_TOO_LARGE", "The request exceeds 64 KiB.")
        raw.extend(chunk)
    if request.method == "DELETE":
        if raw:
            raise BridgeError("BAD_REQUEST", "Deletion accepts an empty body.")
        return
    try:
        body = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_json_object,
            parse_constant=_invalid_json,
        )
        json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (UnicodeError, ValueError, RecursionError):
        raise BridgeError("BAD_REQUEST", "Invalid UTF-8 JSON.") from None
    request._body = bytes(raw)
    request._json = body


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
                # Only schema-owned names may appear in errors (extra keys are untrusted).
                fields = (
                    set(SendMessage.model_fields)
                    | set(RecoverMessage.model_fields)
                    | set(AgentSettingsUpdate.model_fields)
                    | set(AgentTestRequest.model_fields)
                    | {"gemini", "openai", "api_key", "base_url", "body", "path"}
                )
                locations = [
                    ".".join(str(k) for k in error["loc"] if k in fields)
                    for error in exc.errors()[:3]
                ]
                return failure(
                    BridgeError(
                        "INVALID_INPUT",
                        "Invalid field: " + ", ".join(filter(None, locations)),
                    )
                )
            except BridgeError as exc:
                return failure(exc)
            except (APIError, TimeoutError) as exc:
                return failure(upstream_error(exc))

        return run


@asynccontextmanager
async def lifespan(app):
    service = SERVICE
    service.lifespan_users += 1
    try:
        yield
    finally:
        service.lifespan_users -= 1
        if not service.lifespan_users:
            await service.close()


# Pin RFC 9110 phrases so OpenAPI output stays identical across Python 3.12 and 3.13+.
HTTP_STATUS_DESCRIPTIONS = {
    413: "Content Too Large",
    422: "Unprocessable Content",
}


router = APIRouter(
    lifespan=lifespan,
    prefix="/agent",
    route_class=LocalAgentRoute,
    responses={
        code: {
            "model": AgentError,
            **(
                {"description": HTTP_STATUS_DESCRIPTIONS[code]}
                if code in HTTP_STATUS_DESCRIPTIONS
                else {}
            ),
        }
        for code in sorted(set(HTTP_ERRORS.values()))
    },
)


def owner(request):
    return SERVICE.owner(request.cookies.get(COOKIE))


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
    live_providers = (
        [
            provider
            for provider in ("openai", "gemini")
            if (identity, provider) in SERVICE.by_owner
        ]
        if identity
        else []
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Agent-Live-Providers"] = ",".join(live_providers)
    return AgentStatus(**provider_status())


@router.put("/settings", response_model=AgentStatus)
async def save_agent_settings(
    payload: AgentSettingsUpdate, request: Request, response: Response
):
    if not owner(request):
        response.set_cookie(
            COOKIE,
            SERVICE.issue_owner(),
            httponly=True,
            samesite="strict",
            path="/api/agent",
        )
    SERVICE.ensure_idle()
    update_settings(payload.model_dump(exclude_none=True))
    await SERVICE.reset_bridges()
    response.headers["Cache-Control"] = "no-store"
    return AgentStatus(**provider_status())


@router.post("/test", response_model=AgentTestResult)
async def test_agent_connection(
    payload: AgentTestRequest, request: Request, response: Response
):
    if not owner(request):
        response.set_cookie(
            COOKIE,
            SERVICE.issue_owner(),
            httponly=True,
            samesite="strict",
            path="/api/agent",
        )
    response.headers["Cache-Control"] = "no-store"
    return AgentTestResult(**(await SERVICE.test_connection(payload.provider)))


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
        turn = SERVICE.get_bridge(session.provider).recover(session, payload.request_id)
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
    state = await SERVICE.get_bridge(session.provider).cancel(
        session, payload.request_id
    )
    response.status_code = 202 if state == "cancelling" else 200
    return CancelStatus(
        session_id=session_id, request_id=payload.request_id, status=state
    )


@router.delete("/sessions/{session_id}", response_model=DeleteStatus)
async def delete(session_id: UUID, request: Request):
    identity = owner(request)
    session = SERVICE.session(identity, session_id)
    await SERVICE.get_bridge(session.provider).delete(session)
    SERVICE.forget(identity, session)
    return DeleteStatus(session_id=session_id, deleted=True)
