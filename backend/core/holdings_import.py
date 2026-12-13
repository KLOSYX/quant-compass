"""Deterministic fund catalog matching, aggregation, and reconciliation for holdings import."""

from __future__ import annotations

import math
import re
from difflib import SequenceMatcher
from typing import Any, Mapping, Sequence

from core.holdings_csv import (
    default_bucket,
    infer_asset_category,
    is_truncated_name,
    normalize_asset_name,
    parse_asset_ledger_csv,
)

__all__ = [
    "infer_asset_category",
    "match_and_aggregate_rows",
    "normalize_asset_name",
    "parse_asset_ledger_csv",
    "search_fund_catalog",
]

_CODE_PATTERN = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_SHARE_CLASS = re.compile(r"([A-Z])\s*$")


def _has_share_class(norm_name: str) -> bool:
    return bool(_SHARE_CLASS.search(norm_name))


_CATALOG_CACHE: dict[str, Any] = {"source_id": None, "size": 0, "entries": None}


def _is_placeholder_name(code: str, name: str | None) -> bool:
    text = str(name or "").strip()
    return not text or text == code or "(名称未找到)" in text


def _normalized_catalog_base(
    catalog_funds: Mapping[str, str],
) -> list[tuple[str, str, str]]:
    src_id = id(catalog_funds)
    size = len(catalog_funds)
    if (
        _CATALOG_CACHE["source_id"] == src_id
        and _CATALOG_CACHE["size"] == size
        and _CATALOG_CACHE["entries"] is not None
    ):
        return _CATALOG_CACHE["entries"]
    built = [
        (code, str(name), normalize_asset_name(name))
        for code, name in catalog_funds.items()
        if code and name and code not in {"Cash", "PendingCash", "RiskFree"}
    ]
    _CATALOG_CACHE["source_id"] = src_id
    _CATALOG_CACHE["size"] = size
    _CATALOG_CACHE["entries"] = built
    return built


def _build_catalog_index(
    workbench_funds: Mapping[str, str],
    catalog_funds: Mapping[str, str],
) -> tuple[dict[str, str], dict[str, list[str]], list[tuple[str, str, str, bool]]]:
    wb_codes = {
        code
        for code in workbench_funds
        if code and code not in {"Cash", "PendingCash", "RiskFree"}
    }
    merged: dict[str, str] = {}
    by_norm: dict[str, list[str]] = {}
    entries: list[tuple[str, str, str, bool]] = []

    for code, name, norm in _normalized_catalog_base(catalog_funds):
        in_wb = code in wb_codes
        wb_name = workbench_funds.get(code)
        effective_name = (
            str(wb_name) if in_wb and not _is_placeholder_name(code, wb_name) else name
        )
        effective_norm = (
            normalize_asset_name(effective_name) if effective_name != name else norm
        )
        merged[code] = effective_name
        by_norm.setdefault(effective_norm, []).append(code)
        if effective_norm != norm:
            by_norm.setdefault(norm, []).append(code)
        entries.append((code, effective_name, effective_norm, in_wb))

    for code in wb_codes:
        if code in merged:
            continue
        wb_name = str(workbench_funds.get(code) or code)
        norm = normalize_asset_name(wb_name)
        merged[code] = wb_name
        by_norm.setdefault(norm, []).append(code)
        entries.append((code, wb_name, norm, True))
    return merged, by_norm, entries


def _rank_candidates(
    raw_name: str,
    entries: Sequence[tuple[str, str, str, bool]],
    *,
    preferred_codes: set[str],
    limit: int = 5,
) -> list[dict[str, Any]]:
    norm = normalize_asset_name(raw_name)
    if not norm:
        return []
    base = re.sub(r"\([^)]*$", "", norm) or norm
    scored: list[tuple[float, dict[str, Any]]] = []
    for code, name, cand_norm, in_wb in entries:
        if not cand_norm:
            continue
        if cand_norm == norm:
            score = 1.0
        elif cand_norm.startswith(norm):
            score = 0.90 + 0.05 * (len(norm) / max(len(cand_norm), 1))
        elif len(base) >= 4 and cand_norm.startswith(base):
            score = 0.84 + 0.05 * (len(base) / max(len(cand_norm), 1))
        elif len(norm) >= 4 and norm in cand_norm:
            score = 0.78
        elif len(base) >= 4 and base in cand_norm:
            score = 0.72
        else:
            ratio = SequenceMatcher(None, norm, cand_norm).ratio()
            if ratio < 0.55:
                continue
            score = ratio * 0.82
        bonus = 0.03 if in_wb else (0.015 if code in preferred_codes else 0.0)
        scored.append(
            (
                score + bonus,
                {
                    "code": code,
                    "name": name,
                    "score": round(min(score, 1.0), 4),
                    "in_workbench": in_wb,
                    "asset_category": infer_asset_category(name),
                },
            )
        )
    scored.sort(key=lambda item: (-item[0], item[1]["code"]))
    return [item[1] for item in scored[:limit]]


def _match_fund_row(
    raw_name: str,
    merged: Mapping[str, str],
    by_norm: Mapping[str, list[str]],
    entries: Sequence[tuple[str, str, str, bool]],
    workbench_funds: Mapping[str, str],
    preferred_codes: set[str],
) -> dict[str, Any]:
    norm = normalize_asset_name(raw_name)
    truncated = is_truncated_name(raw_name)

    code_match = _CODE_PATTERN.search(raw_name)
    if code_match and code_match.group(1) in merged:
        code = code_match.group(1)
        return {
            "status": "matched",
            "matched_code": code,
            "matched_name": merged[code],
            "in_workbench": code in workbench_funds,
            "warning": None,
            "candidates": [
                {
                    "code": code,
                    "name": merged[code],
                    "score": 1.0,
                    "in_workbench": code in workbench_funds,
                    "asset_category": infer_asset_category(merged[code]),
                }
            ],
        }

    exact_codes = by_norm.get(norm) or []
    if exact_codes and not truncated:
        wb_exact = [c for c in exact_codes if c in workbench_funds]
        chosen = wb_exact[0] if wb_exact else exact_codes[0]
        if len(wb_exact) <= 1 and (wb_exact or len(exact_codes) == 1):
            return {
                "status": "matched",
                "matched_code": chosen,
                "matched_name": merged[chosen],
                "in_workbench": chosen in workbench_funds,
                "warning": None,
                "candidates": [
                    {
                        "code": c,
                        "name": merged[c],
                        "score": 1.0,
                        "in_workbench": c in workbench_funds,
                        "asset_category": infer_asset_category(merged[c]),
                    }
                    for c in (wb_exact or exact_codes)[:5]
                ],
            }

    candidates = _rank_candidates(raw_name, entries, preferred_codes=preferred_codes)
    if truncated:
        return {
            "status": "needs_review",
            "matched_code": None,
            "matched_name": None,
            "in_workbench": False,
            "warning": "truncated_name_check_share_class",
            "candidates": candidates,
        }
    if not candidates:
        return {
            "status": "needs_review",
            "matched_code": None,
            "matched_name": None,
            "in_workbench": False,
            "warning": "fund_not_found_in_catalog",
            "candidates": [],
        }

    if not _has_share_class(norm):
        top_classes = {
            _SHARE_CLASS.search(normalize_asset_name(c["name"])).group(1)
            for c in candidates[:3]
            if _SHARE_CLASS.search(normalize_asset_name(c["name"]))
        }
        top_norm = normalize_asset_name(candidates[0]["name"])
        if len(top_classes) >= 2 or (top_classes and top_norm != norm):
            return {
                "status": "needs_review",
                "matched_code": None,
                "matched_name": None,
                "in_workbench": False,
                "warning": "ambiguous_share_class",
                "candidates": candidates,
            }

    top = candidates[0]
    second_score = candidates[1]["score"] if len(candidates) > 1 else 0.0
    if top["score"] >= 0.92 and (top["score"] - second_score) >= 0.08:
        return {
            "status": "matched",
            "matched_code": top["code"],
            "matched_name": top["name"],
            "in_workbench": top["in_workbench"],
            "warning": None,
            "candidates": candidates,
        }
    return {
        "status": "needs_review",
        "matched_code": None,
        "matched_name": None,
        "in_workbench": False,
        "warning": "ambiguous_fund_match",
        "candidates": candidates,
    }


def match_and_aggregate_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    workbench_funds: Mapping[str, str],
    catalog_funds: Mapping[str, str],
    current_holdings: Mapping[str, float],
    current_cash: float,
    target_has_risk_free: bool = False,
    selected_roles: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Classify, verify fund codes against catalog, and aggregate multi-channel holdings."""
    role_filter = set(selected_roles) if selected_roles else None
    active_rows = [
        dict(row)
        for row in rows
        if role_filter is None or not row.get("role") or row.get("role") in role_filter
    ]
    merged, by_norm, entries = _build_catalog_index(workbench_funds, catalog_funds)

    preferred_codes: set[str] = set()
    for row in active_rows:
        norm = normalize_asset_name(row.get("raw_name", ""))
        if norm in by_norm and not is_truncated_name(row.get("raw_name", "")):
            preferred_codes.update(by_norm[norm])

    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    match_cache: dict[str, dict[str, Any]] = {}
    for row in active_rows:
        raw_name = str(row.get("raw_name") or "").strip()
        category = str(row.get("category") or "").strip()
        raw_amt = row.get("amount") or 0.0
        if (
            isinstance(raw_amt, bool)
            or not isinstance(raw_amt, (int, float))
            or not math.isfinite(raw_amt)
            or raw_amt < 0
            or raw_amt > 1e12
        ):
            continue
        amount = round(float(raw_amt), 2)
        bucket, reason = default_bucket(
            raw_name, category, amount, target_has_risk_free=target_has_risk_free
        )

        if bucket == "fund":
            match = match_cache.get(raw_name)
            if match is None:
                match = _match_fund_row(
                    raw_name, merged, by_norm, entries, workbench_funds, preferred_codes
                )
                match_cache[raw_name] = match
            key_id = (
                match["matched_code"]
                if match["matched_code"]
                else f"review:{normalize_asset_name(raw_name)}"
            )
            group_key = ("fund", key_id)
            asset_cat = infer_asset_category(
                match["matched_name"] or raw_name, category
            )
            status, warning = match["status"], match["warning"]
            matched_code, matched_name = match["matched_code"], match["matched_name"]
            in_workbench, candidates = match["in_workbench"], match["candidates"]
        elif bucket == "cash":
            group_key = ("cash", "Cash")
            asset_cat, status, warning = "cash_equivalent", "matched", None
            matched_code, matched_name, in_workbench, candidates = (
                "Cash",
                "Cash",
                True,
                [],
            )
        elif bucket == "risk_free":
            group_key = ("risk_free", "RiskFree")
            asset_cat, status, warning = "cash_equivalent", "matched", None
            matched_code, matched_name, in_workbench, candidates = (
                "RiskFree",
                "RiskFree",
                True,
                [],
            )
        else:
            group_key = (
                "exclude",
                f"ex:{normalize_asset_name(raw_name)}:{row['row_id']}",
            )
            asset_cat, status, warning = "other", "excluded", None
            matched_code, matched_name, in_workbench, candidates = (
                None,
                raw_name,
                False,
                [],
            )

        if group_key not in grouped:
            prev_amount = None
            if bucket == "cash":
                prev_amount = round(float(current_cash or 0.0), 2)
            elif bucket == "risk_free":
                prev_amount = round(
                    float(current_holdings.get("RiskFree", 0.0) or 0.0), 2
                )
            elif bucket == "fund" and matched_code:
                prev_amount = round(
                    float(current_holdings.get(matched_code, 0.0) or 0.0), 2
                )
            grouped[group_key] = {
                "group_id": f"{group_key[0]}:{group_key[1]}",
                "bucket": bucket,
                "status": status,
                "raw_name": raw_name,
                "category_label": category,
                "matched_code": matched_code,
                "matched_name": matched_name,
                "in_workbench": in_workbench,
                "asset_category": asset_cat,
                "total_amount": 0.0,
                "previous_amount": prev_amount,
                "delta": None,
                "reason": reason,
                "warning": warning,
                "candidates": candidates,
                "ai_suggestion": None,
                "source_rows": [],
            }
        entry = grouped[group_key]
        entry["total_amount"] = round(entry["total_amount"] + amount, 2)
        entry["source_rows"].append(row)

    order = {"fund": 0, "risk_free": 1, "cash": 2, "exclude": 3}
    items = list(grouped.values())
    for item in items:
        if item["previous_amount"] is not None:
            item["delta"] = round(item["total_amount"] - item["previous_amount"], 2)
    items.sort(
        key=lambda item: (
            0 if item["status"] == "needs_review" else 1,
            order.get(item["bucket"], 9),
            -item["total_amount"],
            item["raw_name"],
        )
    )

    matched_codes = {
        item["matched_code"]
        for item in items
        if item["bucket"] in {"fund", "risk_free"} and item["matched_code"]
    }
    unmatched_existing = [
        {
            "code": code,
            "name": workbench_funds.get(code, code),
            "current_amount": round(float(amount), 2),
        }
        for code, amount in current_holdings.items()
        if float(amount or 0.0) > 0.005 and code not in matched_codes
    ]

    summary = {
        "row_count": len(active_rows),
        "fund_group_count": sum(1 for i in items if i["bucket"] == "fund"),
        "fund_total": round(
            sum(i["total_amount"] for i in items if i["bucket"] == "fund"), 2
        ),
        "risk_free_total": round(
            sum(i["total_amount"] for i in items if i["bucket"] == "risk_free"), 2
        ),
        "cash_total": round(
            sum(i["total_amount"] for i in items if i["bucket"] == "cash"), 2
        ),
        "excluded_count": sum(1 for i in items if i["bucket"] == "exclude"),
        "excluded_total": round(
            sum(i["total_amount"] for i in items if i["bucket"] == "exclude"), 2
        ),
        "needs_review_count": sum(1 for i in items if i["status"] == "needs_review"),
    }
    return {
        "grouped_items": items,
        "summary": summary,
        "unmatched_existing_holdings": unmatched_existing,
    }


def search_fund_catalog(
    query: str,
    *,
    workbench_funds: Mapping[str, str],
    catalog_funds: Mapping[str, str],
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Search verified local/official fund catalog by 6-digit code or name."""
    cleaned = str(query or "").strip()
    if not cleaned:
        return []
    _, _, entries = _build_catalog_index(workbench_funds, catalog_funds)
    norm_q = normalize_asset_name(cleaned)
    results: list[tuple[float, dict[str, Any]]] = []
    for code, name, cand_norm, in_wb in entries:
        if code == cleaned:
            score = 1.0
        elif code.startswith(cleaned):
            score = 0.95
        elif cand_norm == norm_q:
            score = 0.94
        elif norm_q in cand_norm:
            score = 0.85
        else:
            continue
        results.append(
            (
                score + (0.02 if in_wb else 0.0),
                {
                    "code": code,
                    "name": name,
                    "in_workbench": in_wb,
                    "asset_category": infer_asset_category(name),
                },
            )
        )
    results.sort(key=lambda item: (-item[0], item[1]["code"]))
    return [item[1] for item in results[: max(1, min(limit, 25))]]
