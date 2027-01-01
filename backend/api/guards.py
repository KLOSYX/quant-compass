"""HTTP boundary guards: domain errors, local origin check, and bounded JSON routes."""

from __future__ import annotations

from functools import wraps
import json
import traceback
from urllib.parse import urlparse

from fastapi import HTTPException, Request, Response, status
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from core.data import get_fund_data
from core.domain import DomainError, FundNavUnavailableError, InvalidInputError

LOCAL_ORIGINS = [
    f"http://{h}:{p}" for h in ("localhost", "127.0.0.1") for p in (3000, 8666)
]


def _http_exception(error: DomainError) -> HTTPException:
    code = (
        status.HTTP_400_BAD_REQUEST
        if isinstance(error, (InvalidInputError, FundNavUnavailableError))
        else status.HTTP_500_INTERNAL_SERVER_ERROR
    )
    return HTTPException(status_code=code, detail=str(error))


async def handle_domain_error(request: Request, error: DomainError) -> Response:
    return await http_exception_handler(request, _http_exception(error))


@wraps(get_fund_data)
def get_fund_data_for_http(*args, **kwargs):
    try:
        return get_fund_data(*args, **kwargs)
    except DomainError as error:
        raise _http_exception(error) from error


def http_route(fn):
    @wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except Exception as exc:
            traceback.print_exc()
            raise HTTPException(status_code=500, detail=str(exc)) from None

    return wrapper


def allowed_origin(request: Request, origin: str, origins=None) -> bool:
    if origin in (LOCAL_ORIGINS if origins is None else origins):
        return True
    parsed = urlparse(origin)
    return (
        parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1"}
        and origin == str(request.base_url).rstrip("/")
    )


def _strict_pairs(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate key")
    return obj


def _reject_nan(_):
    raise ValueError("Invalid JSON number")


async def read_bounded_json(
    request: Request, *, max_bytes: int, reject_duplicates: bool = False
):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > max_bytes:
            return None, "BODY_TOO_LARGE"
        raw.extend(chunk)
    if request.method == "DELETE":
        return (None, "BAD_REQUEST") if raw else (b"", None)
    try:
        kw = {"object_pairs_hook": _strict_pairs} if reject_duplicates else {}
        parsed = json.loads(raw.decode("utf-8"), parse_constant=_reject_nan, **kw)
        json.dumps(parsed, ensure_ascii=False, allow_nan=False)
    except (UnicodeError, ValueError, RecursionError):
        return None, "BAD_REQUEST"
    request._body = bytes(raw)
    request._json = parsed
    return parsed, None


def local_import_route(
    max_bytes: int = 256 * 1024, origins_getter=lambda: LOCAL_ORIGINS
):
    class LocalImportRoute(APIRoute):
        def get_route_handler(self):
            handler = super().get_route_handler()

            async def run(request: Request):
                headers = {"Cache-Control": "no-store"}
                if (
                    origin := request.headers.get("origin")
                ) is not None and not allowed_origin(request, origin, origins_getter()):
                    return JSONResponse(
                        {"detail": "This origin is outside the local workbench."},
                        status_code=403,
                        headers=headers,
                    )
                if request.method == "POST":
                    if (
                        request.headers.get("content-type", "")
                        .split(";")[0]
                        .strip()
                        .lower()
                        != "application/json"
                    ):
                        return JSONResponse(
                            {"detail": "Use application/json."},
                            status_code=415,
                            headers=headers,
                        )
                    _, err = await read_bounded_json(request, max_bytes=max_bytes)
                    if err == "BODY_TOO_LARGE":
                        return JSONResponse(
                            {"detail": "The import payload exceeds 256 KiB."},
                            status_code=413,
                            headers=headers,
                        )
                    if err == "BAD_REQUEST":
                        return JSONResponse(
                            {"detail": "Invalid UTF-8 JSON."},
                            status_code=400,
                            headers=headers,
                        )
                return await handler(request)

            return run

    return LocalImportRoute
