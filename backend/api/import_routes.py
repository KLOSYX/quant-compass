"""Local-only smart holdings import & fund catalog search endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Response

from agent.holdings_import_ai import (
    disambiguate_ambiguous_groups,
    extract_rows_from_text,
)
from api import agent_routes
from api.guards import local_import_route
from api.models import (
    FundSearchResponse,
    ParseHoldingsImportRequest,
    ParseHoldingsImportResponse,
)
from core import data as core_data
from core.holdings_import import (
    match_and_aggregate_rows,
    parse_asset_ledger_csv,
    search_fund_catalog,
)

IMPORT_BODY_LIMIT = 256 * 1024
router = APIRouter(
    prefix="/holdings",
    route_class=local_import_route(
        IMPORT_BODY_LIMIT, lambda: agent_routes.LOCAL_ORIGINS
    ),
)


def _load_catalog_map() -> tuple[dict[str, str], bool]:
    try:
        df = core_data._get_fund_list()
        if df is None or df.empty or "基金简称" not in df.columns:
            return {}, False
        return {str(c): str(n) for c, n in df["基金简称"].items() if c and n}, True
    except Exception:
        return {}, False


@router.post("/parse_import", response_model=ParseHoldingsImportResponse)
async def parse_holdings_import(
    payload: ParseHoldingsImportRequest, response: Response
):
    response.headers["Cache-Control"] = "no-store"
    catalog, catalog_available = await asyncio.to_thread(_load_catalog_map)
    ai_status = "not_requested"
    parsed: dict = {
        "available_months": [],
        "selected_month": None,
        "available_roles": [],
        "available_channels": [],
        "parse_warnings": [],
    }

    if payload.input_mode == "csv" or not (payload.use_ai and payload.cloud_consent):
        try:
            parsed = parse_asset_ledger_csv(
                payload.content, selected_month=payload.selected_month
            )
            rows = parsed["rows"]
        except ValueError as exc:
            detail = (
                str(exc)
                if payload.input_mode == "csv"
                else "Unstructured text extraction requires enabling AI assistance with cloud consent, or pasting a CSV/TSV table."
            )
            raise HTTPException(status_code=422, detail=detail) from None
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
        available_months=parsed["available_months"],
        selected_month=parsed["selected_month"],
        available_roles=parsed["available_roles"],
        available_channels=parsed["available_channels"],
        parse_warnings=parsed["parse_warnings"],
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
        search_fund_catalog, q, workbench_funds={}, catalog_funds=catalog, limit=limit
    )
    return FundSearchResponse(query=q, items=items, catalog_available=catalog_available)
