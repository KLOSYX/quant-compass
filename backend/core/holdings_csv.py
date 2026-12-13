"""CSV/TSV ledger parsing, normalization, and four-bucket default classification."""

from __future__ import annotations

import csv
import io
import math
import re
from typing import Any, Sequence

from core.classification import ASSET_CATEGORIES

_MONTH_ZH = re.compile(r"^(\d{4})年(\d{1,2})月$")
_MONTH_ISO = re.compile(r"^(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?$")
_TRUNCATED_TAIL = re.compile(r"[-（(\s]$|QDII$|LOF$", re.IGNORECASE)

_NAME_HEADERS = (
    "资产名称",
    "基金名称",
    "名称",
    "标的",
    "项目",
    "asset name",
    "fund name",
    "name",
    "fund",
    "asset",
)
_CATEGORY_HEADERS = (
    "分类",
    "类别",
    "资产分类",
    "类型",
    "asset category",
    "category",
    "type",
)
_CHANNEL_HEADERS = ("渠道", "平台", "账户", "机构", "channel", "platform")
_ROLE_HEADERS = (
    "家庭角色",
    "角色",
    "成员",
    "归属",
    "持有人",
    "role",
    "owner",
    "member",
)
_UPDATED_HEADERS = ("更新日期", "更新时间", "日期", "updated_at", "date")
_AMOUNT_HEADERS = (
    "金额",
    "持仓",
    "市值",
    "估值",
    "余额",
    "当前持仓",
    "amount",
    "value",
    "balance",
    "holding",
)

_EXCLUDE_KEYWORDS = (
    "住房公积金",
    "公积金",
    "房产",
    "不动产",
    "车产",
    "社保",
    "医保",
    "养老金账户",
    "负债",
    "房贷",
    "车贷",
    "贷款",
    "信用卡",
    "历史数据",
)
_CASH_KEYWORDS = ("现金", "活期", "余额宝", "微信零钱", "零钱", "储蓄", "银行卡")
_MONEY_MARKET_KEYWORDS = (
    "货币基金",
    "货币",
    "货基",
    "小金库",
    "零钱通",
    "朝朝宝",
    "余利宝",
)
_FUND_CATEGORY_HINTS = ("基金", "黄金", "债券", "股票", "etf", "qdii", "理财")


def normalize_asset_name(text: str) -> str:
    cleaned = (
        str(text or "")
        .strip()
        .replace("（", "(")
        .replace("）", ")")
        .replace("－", "-")
        .replace("—", "-")
    )
    return re.sub(r"\s+", "", cleaned).upper()


def is_truncated_name(raw_name: str) -> bool:
    text = str(raw_name or "").strip()
    if not text:
        return False
    norm = normalize_asset_name(text)
    if norm.count("(") > norm.count(")"):
        return True
    return bool(_TRUNCATED_TAIL.search(norm))


def _month_sort_key(header: str) -> tuple[int, int] | None:
    text = str(header or "").strip()
    match = _MONTH_ZH.match(text) or _MONTH_ISO.match(text)
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    return (year, month) if 1 <= month <= 12 else None


def _find_header(
    headers: Sequence[str],
    aliases: tuple[str, ...],
    *,
    exclude: set[str] | None = None,
) -> str | None:
    blocked = exclude or set()
    candidates = [h for h in headers if h is not None and h not in blocked]
    lowered = {h.strip().lower(): h for h in candidates}
    for alias in aliases:
        if alias.lower() in lowered:
            return lowered[alias.lower()]
    for alias in aliases:
        low_alias = alias.lower()
        for h in candidates:
            if low_alias in h.strip().lower():
                return h
    return None


def _parse_amount(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    text = (
        str(raw)
        .strip()
        .replace(",", "")
        .replace("¥", "")
        .replace("￥", "")
        .replace("元", "")
    )
    if not text or text in {"-", "--", "—"}:
        return 0.0
    try:
        val = float(text)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def infer_asset_category(name: str, category: str = "") -> str:
    combined = f"{name} {category}".lower()
    if "黄金" in combined or "gold" in combined:
        return "gold"
    if any(
        k in combined for k in ("商品", "原油", "能源", "有色", "豆粕", "commodity")
    ):
        return "commodity"
    if any(
        k in combined
        for k in (
            "同业存单",
            "超短债",
            "中短债",
            "短债",
            "纯债",
            "债券",
            "利率债",
            "信用债",
            "债",
            "bond",
        )
    ):
        return "bond"
    if any(k in combined for k in _MONEY_MARKET_KEYWORDS):
        return "money_market"
    if any(
        k in combined
        for k in (
            "股票",
            "混合",
            "指数",
            "etf",
            "联接",
            "qdii",
            "纳斯达克",
            "标普",
            "沪深300",
            "中证",
            "红利",
            "亚太",
            "亚洲",
            "日本",
            "全球",
            "新兴市场",
            "创业板",
            "科创",
            "恒生",
            "equity",
        )
    ):
        return "equity"
    return "other" if "other" in ASSET_CATEGORIES else ASSET_CATEGORIES[-1]


def default_bucket(
    raw_name: str, category: str, amount: float, *, target_has_risk_free: bool
) -> tuple[str, str]:
    combined = f"{raw_name} {category}".lower()
    if amount <= 1e-9 or "历史数据" in combined:
        return "exclude", "zero_or_historical"
    if any(k in combined for k in _EXCLUDE_KEYWORDS):
        return "exclude", "non_investable_asset"
    if any(k in combined for k in _MONEY_MARKET_KEYWORDS):
        return (
            ("risk_free", "money_market_fund")
            if target_has_risk_free
            else ("cash", "money_market_fund")
        )
    if any(k in combined for k in _CASH_KEYWORDS):
        return "cash", "liquid_cash"
    if any(k in combined for k in _FUND_CATEGORY_HINTS):
        return "fund", "fund_holding"
    return "fund", "unclassified_asset"


def parse_asset_ledger_csv(
    content: str, *, selected_month: str | None = None
) -> dict[str, Any]:
    """Parse a household multi-month CSV/TSV ledger into structured rows."""
    text = str(content or "").lstrip("\ufeff").strip()
    if not text:
        raise ValueError("Empty CSV content.")
    first_line = text.splitlines()[0]
    delimiter = "\t" if "\t" in first_line and "," not in first_line else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = [h.strip() for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        raise ValueError("Missing CSV header row.")

    cat_col = _find_header(headers, _CATEGORY_HEADERS)
    channel_col = _find_header(
        headers, _CHANNEL_HEADERS, exclude={c for c in (cat_col,) if c}
    )
    role_col = _find_header(
        headers, _ROLE_HEADERS, exclude={c for c in (cat_col, channel_col) if c}
    )
    updated_col = _find_header(
        headers,
        _UPDATED_HEADERS,
        exclude={c for c in (cat_col, channel_col, role_col) if c},
    )
    name_col = _find_header(
        headers,
        _NAME_HEADERS,
        exclude={c for c in (cat_col, channel_col, role_col, updated_col) if c},
    )
    if name_col is None:
        raise ValueError("Could not locate an asset name column in the CSV header.")

    month_cols = [
        (key, col) for col in headers if (key := _month_sort_key(col)) is not None
    ]
    month_cols.sort(key=lambda item: item[0], reverse=True)
    available_months = [col for _, col in month_cols]

    if available_months:
        value_col = (
            selected_month
            if selected_month and selected_month in available_months
            else available_months[0]
        )
    else:
        value_col = _find_header(headers, _AMOUNT_HEADERS)
        if value_col is None:
            raise ValueError(
                "Could not locate a month or amount column in the CSV header."
            )

    rows: list[dict[str, Any]] = []
    roles_seen: list[str] = []
    channels_seen: list[str] = []
    parse_warnings: list[str] = []

    for index, raw_row in enumerate(reader, start=1):
        cleaned = {
            k.strip(): (v.strip() if isinstance(v, str) else "")
            for k, v in raw_row.items()
            if isinstance(k, str)
        }
        name = cleaned.get(name_col, "")
        if not name:
            continue
        amount = _parse_amount(cleaned.get(value_col))
        if amount is None or amount < 0 or amount > 1e12:
            parse_warnings.append(f"Row {index} ({name}): invalid amount value")
            continue
        role = cleaned.get(role_col, "") if role_col else ""
        channel = cleaned.get(channel_col, "") if channel_col else ""
        if role and role not in roles_seen:
            roles_seen.append(role)
        if channel and channel not in channels_seen:
            channels_seen.append(channel)
        rows.append(
            {
                "row_id": f"r{index}",
                "raw_name": name,
                "category": cleaned.get(cat_col, "") if cat_col else "",
                "channel": channel,
                "role": role,
                "amount": round(float(amount), 2),
                "updated_at": cleaned.get(updated_col, "") if updated_col else "",
            }
        )

    return {
        "rows": rows,
        "available_months": available_months,
        "selected_month": value_col if available_months else None,
        "available_roles": roles_seen,
        "available_channels": channels_seen,
        "parse_warnings": parse_warnings,
    }
