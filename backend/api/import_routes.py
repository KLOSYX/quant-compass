"""Local-only smart holdings import & fund catalog search endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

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
router = APIRouter(prefix="/holdings")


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


def _enforce_local_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is not None and not _allowed_origin(request, origin):
        raise HTTPException(
            status_code=403, detail="This origin is outside the local workbench."
        )


@router.post("/parse_import", response_model=ParseHoldingsImportResponse)
async def parse_holdings_import(payload: ParseHoldingsImportRequest, request: Request):
    _enforce_local_origin(request)
    if len(payload.content.encode("utf-8")) > IMPORT_BODY_LIMIT:
        raise HTTPException(
            status_code=413, detail="The import payload exceeds 256 KiB."
        )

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

    matched = match_and_aggregate_rows(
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
    request: Request,
    q: str = Query(..., min_length=1, max_length=64),
    limit: int = Query(10, ge=1, le=25),
):
    _enforce_local_origin(request)
    catalog, catalog_available = await asyncio.to_thread(_load_catalog_map)
    items = search_fund_catalog(
        q, workbench_funds={}, catalog_funds=catalog, limit=limit
    )
    return FundSearchResponse(query=q, items=items, catalog_available=catalog_available)
