"""Local-only smart holdings import & fund catalog search endpoints."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from agent.holdings_import_ai import (
    disambiguate_ambiguous_groups,
    extract_rows_from_text,
)
from api.agent_routes import _allowed_origin
from api.import_models import (
    FundSearchResponse,
    ParseHoldingsImportRequest,
    ParseHoldingsImportResponse,
)
from core import data as core_data
from core.errors import FundListUnavailableError
from core.holdings_import import (
    match_and_aggregate_rows,
    parse_asset_ledger_csv,
    search_fund_catalog,
)

IMPORT_BODY_LIMIT = 256 * 1024


def _reject_non_finite(_token: str):
    raise ValueError("Invalid JSON number")


class LocalImportRoute(APIRoute):
    """Enforce localhost origin, JSON content type, and 256 KiB streaming cap before parsing."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def run(request: Request):
            origin = request.headers.get("origin")
            if origin is not None and not _allowed_origin(request, origin):
                return JSONResponse(
                    {"detail": "This origin is outside the local workbench."},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )
            if request.method == "POST":
                ctype = (
                    request.headers.get("content-type", "")
                    .split(";")[0]
                    .strip()
                    .lower()
                )
                if ctype != "application/json":
                    return JSONResponse(
                        {"detail": "Use application/json."},
                        status_code=415,
                        headers={"Cache-Control": "no-store"},
                    )
                raw = bytearray()
                async for chunk in request.stream():
                    if len(raw) + len(chunk) > IMPORT_BODY_LIMIT:
                        return JSONResponse(
                            {"detail": "The import payload exceeds 256 KiB."},
                            status_code=413,
                            headers={"Cache-Control": "no-store"},
                        )
                    raw.extend(chunk)
                try:
                    parsed = json.loads(
                        raw.decode("utf-8"), parse_constant=_reject_non_finite
                    )
                    json.dumps(parsed, ensure_ascii=False, allow_nan=False)
                except (UnicodeError, ValueError, RecursionError):
                    return JSONResponse(
                        {"detail": "Invalid UTF-8 JSON."},
                        status_code=400,
                        headers={"Cache-Control": "no-store"},
                    )
                request._body = bytes(raw)
                request._json = parsed
            return await handler(request)

        return run


router = APIRouter(prefix="/holdings", route_class=LocalImportRoute)


def _load_catalog_map() -> tuple[dict[str, str], bool]:
    try:
        df = core_data._get_fund_list()
        if df is None or df.empty or "基金简称" not in df.columns:
            return {}, False
        return {
            str(code): str(name)
            for code, name in df["基金简称"].items()
            if code and name
        }, True
    except (FundListUnavailableError, Exception):
        return {}, False


@router.post("/parse_import", response_model=ParseHoldingsImportResponse)
async def parse_holdings_import(
    payload: ParseHoldingsImportRequest, response: Response
):
    response.headers["Cache-Control"] = "no-store"
    catalog, catalog_available = await asyncio.to_thread(_load_catalog_map)
    ai_status = "not_requested"
    available_months: list[str] = []
    selected_month: str | None = None
    available_roles: list[str] = []
    available_channels: list[str] = []
    parse_warnings: list[str] = []

    if payload.input_mode == "csv":
        try:
            parsed = parse_asset_ledger_csv(
                payload.content, selected_month=payload.selected_month
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        rows = parsed["rows"]
        available_months = parsed["available_months"]
        selected_month = parsed["selected_month"]
        available_roles = parsed["available_roles"]
        available_channels = parsed["available_channels"]
        parse_warnings = parsed["parse_warnings"]
    else:
        if not payload.use_ai or not payload.cloud_consent:
            # Allow structured CSV/TSV pasted directly in text mode without AI
            try:
                parsed = parse_asset_ledger_csv(
                    payload.content, selected_month=payload.selected_month
                )
                rows = parsed["rows"]
                available_months = parsed["available_months"]
                selected_month = parsed["selected_month"]
                available_roles = parsed["available_roles"]
                available_channels = parsed["available_channels"]
                parse_warnings = parsed["parse_warnings"]
            except ValueError:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Unstructured text extraction requires enabling AI assistance "
                        "with cloud consent, or pasting a CSV/TSV table."
                    ),
                ) from None
        else:
            rows, ai_status = await extract_rows_from_text(
                payload.content, payload.provider
            )
            if not rows and ai_status in {"unconfigured", "failed_fallback"}:
                raise HTTPException(
                    status_code=503 if ai_status == "unconfigured" else 502,
                    detail="AI text extraction could not parse any holdings.",
                )

    matched = await asyncio.to_thread(
        match_and_aggregate_rows,
        rows,
        workbench_funds=payload.workbench_funds,
        catalog_funds=catalog,
        current_holdings=payload.current_holdings,
        current_cash=payload.current_cash,
        target_has_risk_free=payload.target_has_risk_free,
        selected_roles=payload.selected_roles,
    )

    if payload.input_mode == "csv" and payload.use_ai and payload.cloud_consent:
        suggestions, ai_status = await disambiguate_ambiguous_groups(
            matched["grouped_items"], payload.provider
        )
        for item in matched["grouped_items"]:
            if item["group_id"] in suggestions:
                item["ai_suggestion"] = suggestions[item["group_id"]]

    return ParseHoldingsImportResponse(
        input_mode=payload.input_mode,
        available_months=available_months,
        selected_month=selected_month,
        available_roles=available_roles,
        available_channels=available_channels,
        parse_warnings=parse_warnings,
        grouped_items=matched["grouped_items"],
        summary=matched["summary"],
        unmatched_existing_holdings=matched["unmatched_existing_holdings"],
        ai_status=ai_status,
        catalog_available=catalog_available,
    )


@router.get("/search_funds", response_model=FundSearchResponse)
async def search_funds(
    response: Response,
    q: str = Query(..., min_length=1, max_length=64),
    limit: int = Query(10, ge=1, le=25),
):
    response.headers["Cache-Control"] = "no-store"
    catalog, catalog_available = await asyncio.to_thread(_load_catalog_map)
    items = await asyncio.to_thread(
        search_fund_catalog,
        q,
        workbench_funds={},
        catalog_funds=catalog,
        limit=limit,
    )
    return FundSearchResponse(query=q, items=items, catalog_available=catalog_available)
