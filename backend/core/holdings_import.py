"""CSV/TSV ledger parsing, four-bucket classification, fund catalog matching, and aggregation."""

from __future__ import annotations

import csv
from difflib import SequenceMatcher
import io
import math
import re
from typing import Any, Mapping, Sequence

from core.domain import ASSET_CATEGORIES

_MONTH_ZH = re.compile(r"^(\d{4})年(\d{1,2})月$")
_MONTH_ISO = re.compile(r"^(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?$")
_TRUNCATED_TAIL = re.compile(r"[-（(\s]$|QDII$|LOF$", re.IGNORECASE)
_CODE_PATTERN = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_SHARE_CLASS = re.compile(r"([A-Z])\s*$")
_SPECIAL_CODES = frozenset({"Cash", "PendingCash", "RiskFree"})

_HEADER_ALIASES = {
    "category": ("asset category", *"分类 类别 资产分类 类型 category type".split()),
    "channel": tuple("渠道 平台 账户 机构 channel platform".split()),
    "role": tuple("家庭角色 角色 成员 归属 持有人 role owner member".split()),
    "updated": tuple("更新日期 更新时间 日期 updated_at date".split()),
    "name": (
        "asset name",
        "fund name",
        *"资产名称 基金名称 名称 标的 项目 name fund asset".split(),
    ),
    "amount": tuple(
        "金额 持仓 市值 估值 余额 当前持仓 amount value balance holding".split()
    ),
}
_EXCLUDE_KW = tuple(
    "住房公积金 公积金 房产 不动产 车产 社保 医保 养老金账户 负债 房贷 车贷 贷款 信用卡 历史数据".split()
)
_CASH_KW = tuple("现金 活期 余额宝 微信零钱 零钱 储蓄 银行卡".split())
_MMF_KW = tuple("货币基金 货币 货基 小金库 零钱通 朝朝宝 余利宝".split())
_FUND_HINTS = tuple("基金 黄金 债券 股票 etf qdii 理财".split())
_CAT_RULES = (
    ("gold", ("黄金", "gold")),
    ("commodity", tuple("商品 原油 能源 有色 豆粕 commodity".split())),
    (
        "bond",
        tuple("同业存单 超短债 中短债 短债 纯债 债券 利率债 信用债 债 bond".split()),
    ),
    ("money_market", _MMF_KW),
    (
        "equity",
        tuple(
            "股票 混合 指数 etf 联接 qdii 纳斯达克 标普 沪深300 中证 红利 亚太 亚洲 日本 全球 新兴市场 创业板 科创 恒生 equity".split()
        ),
    ),
)
_CATALOG_CACHE: dict[str, Any] = {"source_id": None, "size": 0, "entries": None}


def normalize_asset_name(text: str) -> str:
    return re.sub(
        r"\s+", "", str(text or "").strip().translate(str.maketrans("（）－—", "()--"))
    ).upper()


def is_truncated_name(raw_name: str) -> bool:
    norm = normalize_asset_name(raw_name)
    return bool(norm) and (
        norm.count("(") > norm.count(")") or bool(_TRUNCATED_TAIL.search(norm))
    )


def infer_asset_category(name: str, category: str = "") -> str:
    combined = f"{name} {category}".lower()
    for target, keywords in _CAT_RULES:
        if any(k in combined for k in keywords):
            return target
    return "other" if "other" in ASSET_CATEGORIES else ASSET_CATEGORIES[-1]


def default_bucket(
    raw_name: str, category: str, amount: float, *, target_has_risk_free: bool
) -> tuple[str, str]:
    combined = f"{raw_name} {category}".lower()
    if amount <= 1e-9 or "历史数据" in combined:
        return "exclude", "zero_or_historical"
    if any(k in combined for k in _EXCLUDE_KW):
        return "exclude", "non_investable_asset"
    if any(k in combined for k in _MMF_KW):
        return ("risk_free" if target_has_risk_free else "cash"), "money_market_fund"
    if any(k in combined for k in _CASH_KW):
        return "cash", "liquid_cash"
    return "fund", (
        "fund_holding"
        if any(k in combined for k in _FUND_HINTS)
        else "unclassified_asset"
    )


def _find_header(
    headers: Sequence[str], aliases: tuple[str, ...], exclude: set[str]
) -> str | None:
    cands = [h for h in headers if h is not None and h not in exclude]
    lowered = {h.strip().lower(): h for h in cands}
    for a in aliases:
        if a.lower() in lowered:
            return lowered[a.lower()]
    return next(
        (h for a in aliases for h in cands if a.lower() in h.strip().lower()), None
    )


def _parse_amount(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if math.isfinite(raw) else None
    text = re.sub(r"[,¥￥元]", "", str(raw).strip())
    if not text or text in {"-", "--", "—"}:
        return 0.0
    try:
        val = float(text)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def parse_asset_ledger_csv(
    content: str, *, selected_month: str | None = None
) -> dict[str, Any]:
    text = str(content or "").lstrip("\ufeff").strip()
    if not text:
        raise ValueError("Empty CSV content.")
    first_line = text.splitlines()[0]
    reader = csv.DictReader(
        io.StringIO(text),
        delimiter="\t" if "\t" in first_line and "," not in first_line else ",",
    )
    headers = [h.strip() for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        raise ValueError("Missing CSV header row.")

    cols: dict[str, str | None] = {}
    used: set[str] = set()
    for key in ("category", "channel", "role", "updated", "name"):
        if found := _find_header(headers, _HEADER_ALIASES[key], used):
            used.add(found)
        cols[key] = found
    if cols["name"] is None:
        raise ValueError("Could not locate an asset name column in the CSV header.")

    month_cols = sorted(
        (
            ((int(m.group(1)), int(m.group(2))), col)
            for col in headers
            if (m := _MONTH_ZH.match(col.strip()) or _MONTH_ISO.match(col.strip()))
            and 1 <= int(m.group(2)) <= 12
        ),
        key=lambda x: x[0],
        reverse=True,
    )
    avail_months = [col for _, col in month_cols]
    value_col = (
        (selected_month if selected_month in avail_months else avail_months[0])
        if avail_months
        else _find_header(headers, _HEADER_ALIASES["amount"], set())
    )
    if value_col is None:
        raise ValueError("Could not locate a month or amount column in the CSV header.")

    rows, roles, channels, warnings = [], [], [], []
    for idx, raw_row in enumerate(reader, 1):
        cleaned = {
            k.strip(): (v.strip() if isinstance(v, str) else "")
            for k, v in raw_row.items()
            if isinstance(k, str)
        }
        if not (name := cleaned.get(cols["name"], "")):
            continue
        amount = _parse_amount(cleaned.get(value_col))
        if amount is None or amount < 0 or amount > 1e12:
            warnings.append(f"Row {idx} ({name}): invalid amount value")
            continue
        role = cleaned.get(cols["role"], "") if cols["role"] else ""
        channel = cleaned.get(cols["channel"], "") if cols["channel"] else ""
        if role and role not in roles:
            roles.append(role)
        if channel and channel not in channels:
            channels.append(channel)
        rows.append(
            {
                "row_id": f"r{idx}",
                "raw_name": name,
                "category": cleaned.get(cols["category"], "")
                if cols["category"]
                else "",
                "channel": channel,
                "role": role,
                "amount": round(float(amount), 2),
                "updated_at": cleaned.get(cols["updated"], "")
                if cols["updated"]
                else "",
            }
        )
    return {
        "rows": rows,
        "available_months": avail_months,
        "selected_month": value_col if avail_months else None,
        "available_roles": roles,
        "available_channels": channels,
        "parse_warnings": warnings,
    }


def _cand(
    code: str, name: str, in_wb: bool, score: float | None = None
) -> dict[str, Any]:
    out = {
        "code": code,
        "name": name,
        "in_workbench": in_wb,
        "asset_category": infer_asset_category(name),
    }
    if score is not None:
        out["score"] = round(min(score, 1.0), 4)
    return out


def _build_catalog_index(
    workbench_funds: Mapping[str, str], catalog_funds: Mapping[str, str]
):
    src_id, size = id(catalog_funds), len(catalog_funds)
    if (
        _CATALOG_CACHE["source_id"] != src_id
        or _CATALOG_CACHE["size"] != size
        or _CATALOG_CACHE["entries"] is None
    ):
        _CATALOG_CACHE.update(
            source_id=src_id,
            size=size,
            entries=[
                (c, str(n), normalize_asset_name(n))
                for c, n in catalog_funds.items()
                if c and n and c not in _SPECIAL_CODES
            ],
        )
    wb_codes = {c for c in workbench_funds if c and c not in _SPECIAL_CODES}
    merged: dict[str, str] = {}
    by_norm: dict[str, list[str]] = {}
    entries: list[tuple[str, str, str, bool]] = []
    for code, name, norm in _CATALOG_CACHE["entries"]:
        in_wb = code in wb_codes
        wb_name = str(workbench_funds.get(code) or "").strip()
        eff_name = (
            wb_name
            if in_wb and wb_name and wb_name != code and "(名称未找到)" not in wb_name
            else name
        )
        eff_norm = normalize_asset_name(eff_name) if eff_name != name else norm
        merged[code] = eff_name
        by_norm.setdefault(eff_norm, []).append(code)
        if eff_norm != norm:
            by_norm.setdefault(norm, []).append(code)
        entries.append((code, eff_name, eff_norm, in_wb))
    for code in wb_codes - merged.keys():
        wb_name = str(workbench_funds.get(code) or code)
        norm = normalize_asset_name(wb_name)
        merged[code] = wb_name
        by_norm.setdefault(norm, []).append(code)
        entries.append((code, wb_name, norm, True))
    return merged, by_norm, entries


def _rank_candidates(
    raw_name: str, entries, *, preferred_codes: set[str], limit: int = 5
) -> list[dict[str, Any]]:
    norm = normalize_asset_name(raw_name)
    if not norm:
        return []
    base = re.sub(r"\([^)]*$", "", norm) or norm
    scored = []
    for code, name, cn, in_wb in entries:
        if not cn:
            continue
        if cn == norm:
            score = 1.0
        elif cn.startswith(norm):
            score = 0.90 + 0.05 * (len(norm) / max(len(cn), 1))
        elif len(base) >= 4 and cn.startswith(base):
            score = 0.84 + 0.05 * (len(base) / max(len(cn), 1))
        elif len(norm) >= 4 and norm in cn:
            score = 0.78
        elif len(base) >= 4 and base in cn:
            score = 0.72
        elif (ratio := SequenceMatcher(None, norm, cn).ratio()) >= 0.55:
            score = ratio * 0.82
        else:
            continue
        bonus = 0.03 if in_wb else (0.015 if code in preferred_codes else 0.0)
        scored.append((score + bonus, _cand(code, name, in_wb, score)))
    scored.sort(key=lambda item: (-item[0], item[1]["code"]))
    return [item[1] for item in scored[:limit]]


def _match_fund_row(
    raw_name, merged, by_norm, entries, workbench_funds, preferred_codes
) -> dict[str, Any]:
    def res(status, code, warning, cands):
        return {
            "status": status,
            "matched_code": code,
            "matched_name": merged[code] if code else None,
            "in_workbench": bool(code and code in workbench_funds),
            "warning": warning,
            "candidates": cands,
        }

    norm, truncated = normalize_asset_name(raw_name), is_truncated_name(raw_name)
    if (cm := _CODE_PATTERN.search(raw_name)) and cm.group(1) in merged:
        c = cm.group(1)
        return res("matched", c, None, [_cand(c, merged[c], c in workbench_funds, 1.0)])
    exact = by_norm.get(norm) or []
    if exact and not truncated:
        wb_exact = [c for c in exact if c in workbench_funds]
        if len(wb_exact) <= 1 and (wb_exact or len(exact) == 1):
            chosen = wb_exact[0] if wb_exact else exact[0]
            return res(
                "matched",
                chosen,
                None,
                [
                    _cand(c, merged[c], c in workbench_funds, 1.0)
                    for c in (wb_exact or exact)[:5]
                ],
            )

    cands = _rank_candidates(raw_name, entries, preferred_codes=preferred_codes)
    if truncated:
        return res("needs_review", None, "truncated_name_check_share_class", cands)
    if not cands:
        return res("needs_review", None, "fund_not_found_in_catalog", [])
    if not _SHARE_CLASS.search(norm):
        top_classes = {
            m.group(1)
            for c in cands[:3]
            if (m := _SHARE_CLASS.search(normalize_asset_name(c["name"])))
        }
        if len(top_classes) >= 2 or (
            top_classes and normalize_asset_name(cands[0]["name"]) != norm
        ):
            return res("needs_review", None, "ambiguous_share_class", cands)
    second = cands[1]["score"] if len(cands) > 1 else 0.0
    if cands[0]["score"] >= 0.92 and (cands[0]["score"] - second) >= 0.08:
        return res("matched", cands[0]["code"], None, cands)
    return res("needs_review", None, "ambiguous_fund_match", cands)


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
    role_filter = set(selected_roles) if selected_roles else None
    active_rows = [
        dict(r)
        for r in rows
        if role_filter is None or not r.get("role") or r.get("role") in role_filter
    ]
    merged, by_norm, entries = _build_catalog_index(workbench_funds, catalog_funds)
    preferred = {
        c
        for r in active_rows
        if not is_truncated_name(r.get("raw_name", ""))
        for c in by_norm.get(normalize_asset_name(r.get("raw_name", "")), ())
    }
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    cache: dict[str, dict[str, Any]] = {}
    for row in active_rows:
        raw_name, cat_label, raw_amt = (
            str(row.get("raw_name") or "").strip(),
            str(row.get("category") or "").strip(),
            row.get("amount") or 0.0,
        )
        if (
            isinstance(raw_amt, bool)
            or not isinstance(raw_amt, (int, float))
            or not math.isfinite(raw_amt)
            or not (0 <= raw_amt <= 1e12)
        ):
            continue
        amount = round(float(raw_amt), 2)
        bucket, reason = default_bucket(
            raw_name, cat_label, amount, target_has_risk_free=target_has_risk_free
        )
        if bucket == "fund":
            m = cache.setdefault(
                raw_name,
                _match_fund_row(
                    raw_name, merged, by_norm, entries, workbench_funds, preferred
                ),
            )
            gkey = (
                "fund",
                m["matched_code"] or f"review:{normalize_asset_name(raw_name)}",
            )
            asset_cat, meta = (
                infer_asset_category(m["matched_name"] or raw_name, cat_label),
                (
                    m["status"],
                    m["warning"],
                    m["matched_code"],
                    m["matched_name"],
                    m["in_workbench"],
                    m["candidates"],
                ),
            )
        elif bucket in {"cash", "risk_free"}:
            code = "Cash" if bucket == "cash" else "RiskFree"
            gkey, asset_cat, meta = (
                (bucket, code),
                "cash_equivalent",
                ("matched", None, code, code, True, []),
            )
        else:
            gkey, asset_cat, meta = (
                ("exclude", f"ex:{normalize_asset_name(raw_name)}:{row['row_id']}"),
                "other",
                ("excluded", None, None, raw_name, False, []),
            )

        if gkey not in grouped:
            status, warning, m_code, m_name, in_wb, cands = meta
            prev = (
                round(float(current_cash or 0.0), 2)
                if bucket == "cash"
                else (
                    round(float(current_holdings.get(m_code, 0.0) or 0.0), 2)
                    if bucket in {"risk_free", "fund"} and m_code
                    else None
                )
            )
            grouped[gkey] = {
                "group_id": f"{gkey[0]}:{gkey[1]}",
                "bucket": bucket,
                "status": status,
                "raw_name": raw_name,
                "category_label": cat_label,
                "matched_code": m_code,
                "matched_name": m_name,
                "in_workbench": in_wb,
                "asset_category": asset_cat,
                "total_amount": 0.0,
                "previous_amount": prev,
                "delta": None,
                "reason": reason,
                "warning": warning,
                "candidates": cands,
                "ai_suggestion": None,
                "source_rows": [],
            }
        grouped[gkey]["total_amount"] = round(grouped[gkey]["total_amount"] + amount, 2)
        grouped[gkey]["source_rows"].append(row)

    order = {"fund": 0, "risk_free": 1, "cash": 2, "exclude": 3}
    items = list(grouped.values())
    totals = dict.fromkeys(order, 0.0)
    counts = dict.fromkeys(("fund", "exclude", "needs_review"), 0)
    for it in items:
        if it["previous_amount"] is not None:
            it["delta"] = round(it["total_amount"] - it["previous_amount"], 2)
        totals[it["bucket"]] += it["total_amount"]
        if it["bucket"] in counts:
            counts[it["bucket"]] += 1
        if it["status"] == "needs_review":
            counts["needs_review"] += 1
    items.sort(
        key=lambda i: (
            0 if i["status"] == "needs_review" else 1,
            order.get(i["bucket"], 9),
            -i["total_amount"],
            i["raw_name"],
        )
    )
    matched_codes = {
        i["matched_code"]
        for i in items
        if i["bucket"] in {"fund", "risk_free"} and i["matched_code"]
    }
    return {
        "grouped_items": items,
        "summary": {
            "row_count": len(active_rows),
            "fund_group_count": counts["fund"],
            "fund_total": round(totals["fund"], 2),
            "risk_free_total": round(totals["risk_free"], 2),
            "cash_total": round(totals["cash"], 2),
            "excluded_count": counts["exclude"],
            "excluded_total": round(totals["exclude"], 2),
            "needs_review_count": counts["needs_review"],
        },
        "unmatched_existing_holdings": [
            {
                "code": c,
                "name": workbench_funds.get(c, c),
                "current_amount": round(float(a), 2),
            }
            for c, a in current_holdings.items()
            if float(a or 0.0) > 0.005 and c not in matched_codes
        ],
    }


def search_fund_catalog(
    query: str,
    *,
    workbench_funds: Mapping[str, str],
    catalog_funds: Mapping[str, str],
    limit: int = 10,
) -> list[dict[str, Any]]:
    cleaned = str(query or "").strip()
    if not cleaned:
        return []
    _, _, entries = _build_catalog_index(workbench_funds, catalog_funds)
    norm_q = normalize_asset_name(cleaned)
    results = [
        (score + (0.02 if in_wb else 0.0), _cand(code, name, in_wb))
        for code, name, cn, in_wb in entries
        if (
            score := 1.0
            if code == cleaned
            else (
                0.95
                if code.startswith(cleaned)
                else (0.94 if cn == norm_q else (0.85 if norm_q in cn else 0.0))
            )
        )
    ]
    results.sort(key=lambda item: (-item[0], item[1]["code"]))
    return [item[1] for item in results[: max(1, min(limit, 25))]]
