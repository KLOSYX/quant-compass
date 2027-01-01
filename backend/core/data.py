"""Market data retrieval, money-fund NAV construction, alignment, and total-return gates."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timezone
import math
import threading
import time
from typing import Any

import akshare as ak
import pandas as pd
import requests

from core.domain import (
    CorporateAction,
    FundListUnavailableError,
    FundNavUnavailableError,
    InvalidInputError,
    ReturnQuality,
)
from core.history_proxy import apply_history_proxies_to_loaded_data, history_window_raw
from core.nav_reconcile import (
    build_market_snapshot,
    cutoff_histories,
    dedup_dated_series,
    distribution_per_share_with_precision,
    infer_series_precisions,
    reconcile_open_fund_actions,
    reconstruct_total_return_index,
)
from core.risk import (
    apply_fund_fee_drag,
    ensure_risk_free_column,
    prepare_nav_for_analysis,
)

__all__ = [
    "apply_fund_fee_drag",
    "ensure_risk_free_column",
    "estimation_total_return_nav",
    "get_fund_data",
    "get_fund_names",
    "prepare_nav_for_analysis",
]

FUND_LIST_CACHE = None
_FUND_LIST_LOCK = threading.Lock()
MONEY_FUND_NAV_CACHE: dict[str, tuple[float, pd.Series]] = {}
MONEY_FUND_NAV_CACHE_TTL_SECONDS = 6 * 60 * 60
OPEN_FUND_NAV_CACHE: dict[str, tuple[float, pd.Series]] = {}
OPEN_FUND_NAV_CACHE_TTL_SECONDS = 15 * 60
_DEFAULT_EM_FETCHER = ak.fund_open_fund_info_em
MONEY_FUND_HISTORY_URL = "https://api.fund.eastmoney.com/f10/lsjz"
MONEY_FUND_PAGE_SIZE = 20
MONEY_FUND_REQUEST_TIMEOUT_SECONDS = 30
MONEY_FUND_HISTORY_COLUMNS = [
    "净值日期",
    "每万份收益",
    "7日年化收益率",
    "申购状态",
    "赎回状态",
]


class _FundDataSchemaError(ValueError):
    """Raised when a provider response cannot be interpreted safely."""


def _distribution_per_share(row) -> float:
    return distribution_per_share_with_precision(row)[0]


def _get_fund_list() -> pd.DataFrame:
    global FUND_LIST_CACHE
    if FUND_LIST_CACHE is not None:
        return FUND_LIST_CACHE
    with _FUND_LIST_LOCK:
        if FUND_LIST_CACHE is None:
            try:
                FUND_LIST_CACHE = (
                    ak.fund_name_em()
                    .drop_duplicates(subset=["基金代码"], keep="first")
                    .set_index("基金代码")
                )
            except Exception as exc:
                raise FundListUnavailableError(
                    f"Failed to initialize fund list cache: {exc}"
                ) from exc
    return FUND_LIST_CACHE


def get_fund_names(fund_codes: list[str]) -> dict[str, str]:
    fl = _get_fund_list()
    return {
        c: (str(fl.loc[c]["基金简称"]) if c in fl.index else f"{c} (名称未找到)")
        for c in dict.fromkeys(fund_codes)
    }


def _fetch_with_retry(fetcher, code: str, max_retries: int = 5) -> pd.DataFrame:
    delay = 1
    for attempt in range(max_retries):
        try:
            return fetcher()
        except _FundDataSchemaError:
            raise
        except Exception:
            if attempt == max_retries - 1:
                raise
            time.sleep(delay)
            delay *= 2


def _normalize_money_fund_history(rows: list[Any]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=MONEY_FUND_HISTORY_COLUMNS)
    if all(isinstance(r, dict) for r in rows):
        frame = pd.DataFrame.from_records(rows)
        if missing := sorted(
            {"FSRQ", "DWJZ", "LJJZ", "SGZT", "SHZT"} - set(frame.columns)
        ):
            raise _FundDataSchemaError(
                "货币基金接口返回缺少字段: " + ", ".join(missing)
            )
        norm = frame.rename(
            columns=dict(
                zip(
                    ("FSRQ", "DWJZ", "LJJZ", "SGZT", "SHZT"), MONEY_FUND_HISTORY_COLUMNS
                )
            )
        )[MONEY_FUND_HISTORY_COLUMNS].copy()
    elif all(isinstance(r, (list, tuple)) for r in rows):
        frame = pd.DataFrame(rows)
        if frame.shape[1] < 9:
            raise _FundDataSchemaError(f"货币基金接口返回列数不足: {frame.shape[1]}")
        norm = frame.iloc[:, [0, 1, 2, 7, 8]].copy()
        norm.columns = MONEY_FUND_HISTORY_COLUMNS
    else:
        raise _FundDataSchemaError("货币基金接口返回记录格式无法识别")
    norm["净值日期"] = pd.to_datetime(norm["净值日期"], errors="coerce")
    for col in ("每万份收益", "7日年化收益率"):
        norm[col] = pd.to_numeric(norm[col], errors="coerce")
    dedup_dated_series(
        norm["净值日期"],
        norm["每万份收益"],
        conflict_prefix="货币基金历史收益存在同日冲突记录",
    )
    norm = (
        norm.sort_values("净值日期", ignore_index=True)
        .drop_duplicates(subset=["净值日期", "每万份收益"], keep="first")
        .reset_index(drop=True)
    )
    norm["净值日期"] = pd.to_datetime(norm["净值日期"], errors="coerce").dt.date
    return norm


def _fetch_money_fund_history(code: str) -> pd.DataFrame:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/80.0.3987.149 Safari/537.36",
        "Referer": f"https://fundf10.eastmoney.com/jjjz_{code}.html",
        "Host": "api.fund.eastmoney.com",
    }

    def fetch_page(page: int) -> dict:
        resp = requests.get(
            MONEY_FUND_HISTORY_URL,
            params={
                "fundCode": code,
                "pageIndex": str(page),
                "pageSize": str(MONEY_FUND_PAGE_SIZE),
                "startDate": "",
                "endDate": "",
                "_": round(time.time() * 1000),
            },
            headers=headers,
            timeout=MONEY_FUND_REQUEST_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict):
            raise _FundDataSchemaError("货币基金接口返回不是 JSON 对象")
        return payload

    def extract_rows(payload: dict) -> list[Any]:
        data = payload.get("Data")
        if data is None:
            return []
        if not isinstance(data, dict):
            raise _FundDataSchemaError("货币基金接口 Data 字段格式无法识别")
        rows = data.get("LSJZList")
        if rows is None:
            return []
        if not isinstance(rows, list):
            raise _FundDataSchemaError("货币基金接口 LSJZList 字段格式无法识别")
        return rows

    first = fetch_page(1)
    first_rows = extract_rows(first)
    try:
        total = int(first.get("TotalCount") or 0)
    except (TypeError, ValueError) as exc:
        raise _FundDataSchemaError("货币基金接口 TotalCount 字段格式无法识别") from exc
    if not first_rows:
        if total > 0:
            raise _FundDataSchemaError("货币基金接口返回总数但第一页为空")
        return _normalize_money_fund_history([])
    rows = list(first_rows)
    for page in range(2, max(1, math.ceil(total / MONEY_FUND_PAGE_SIZE)) + 1):
        rows.extend(extract_rows(fetch_page(page)))
    return _normalize_money_fund_history(rows)


def _build_money_fund_nav(fund_history: pd.DataFrame) -> pd.Series:
    if fund_history.empty or not {"净值日期", "每万份收益"}.issubset(
        fund_history.columns
    ):
        raise ValueError("货币基金历史收益数据为空或缺少每万份收益字段")
    ret = dedup_dated_series(
        fund_history["净值日期"],
        pd.to_numeric(fund_history["每万份收益"], errors="coerce") / 10000.0,
        conflict_prefix="货币基金历史收益存在同日冲突记录",
        empty_error="货币基金历史收益数据中没有可用记录",
    )
    return pd.Series(
        (1.0 + ret.to_numpy(dtype=float)).cumprod(),
        index=ret.index,
        name="单位净值",
        dtype=float,
    )


def _get_fund_nav(code: str, fund_type: str) -> pd.Series:
    if "货币" in fund_type:
        if (cached := MONEY_FUND_NAV_CACHE.get(code)) and time.time() - cached[
            0
        ] < MONEY_FUND_NAV_CACHE_TTL_SECONDS:
            return cached[1].copy()
        nav = _build_money_fund_nav(
            _fetch_with_retry(lambda: _fetch_money_fund_history(code), code)
        )
        nav.attrs["corporate_actions"] = ()
        nav.attrs["return_quality"] = ReturnQuality(
            status="verified",
            corporate_action_coverage_complete=True,
            reconciliation_tolerance=0.0,
            availability_quality="observed",
        )
        MONEY_FUND_NAV_CACHE[code] = (time.time(), nav.copy())
        return nav

    use_cache = ak.fund_open_fund_info_em is _DEFAULT_EM_FETCHER
    if (
        use_cache
        and (cached := OPEN_FUND_NAV_CACHE.get(code))
        and time.time() - cached[0] < OPEN_FUND_NAV_CACHE_TTL_SECONDS
    ):
        return cached[1].copy()
    hist = _fetch_with_retry(
        lambda: ak.fund_open_fund_info_em(symbol=code, indicator="单位净值走势"), code
    )
    if hist.empty or not {"净值日期", "单位净值"}.issubset(hist.columns):
        raise ValueError("开放式基金净值数据为空或字段不完整")
    unit_p, unit_basis = infer_series_precisions(
        hist["单位净值"], hist["净值日期"], "unit_nav"
    )
    nav = dedup_dated_series(
        hist["净值日期"],
        hist["单位净值"],
        conflict_prefix="开放式基金净值存在同日冲突记录",
        empty_error="开放式基金净值数据中没有可用记录",
        name="单位净值",
        index_name="净值日期",
    )
    nav = reconcile_open_fund_actions(
        code=code,
        nav=nav,
        unit_nav_precisions=unit_p,
        unit_nav_precision_basis=unit_basis,
        em_fetcher=ak.fund_open_fund_info_em,
        fetch_with_retry=_fetch_with_retry,
    )
    if (
        use_cache
        and nav.attrs.get("return_quality")
        and nav.attrs["return_quality"].status == "reconciled"
    ):
        OPEN_FUND_NAV_CACHE[code] = (time.time(), nav.copy())
    return nav


def _dist_outside_window(
    action: CorporateAction, win_start: pd.Timestamp, win_end: pd.Timestamp
) -> bool:
    if action.kind != "cash_distribution":
        return False
    if action.ex_date is not None and action.payment_date is not None:
        settle = (
            max(action.payment_date, action.confirmation_date)
            if action.confirmation_date is not None
            else action.payment_date
        )
        if max(action.ex_date, settle) <= win_start and (
            action.record_date is None or action.record_date <= win_start
        ):
            return True
    if action.record_date is not None and action.ex_date is not None:
        if min(action.record_date, action.ex_date) > win_end and all(
            d is None or d > win_end
            for d in (action.payment_date, action.confirmation_date)
        ):
            return True
    return False


def get_fund_data(
    fund_codes: list[str],
    start_date: date | None,
    end_date: date | None,
    risk_free_rate: float | None,
    *,
    align_codes: Sequence[str] | None = None,
    history_proxies: dict | None = None,
) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
    fund_list = _get_fund_list()
    daily_fund, daily_tr, quality_map, raw_responses, names = {}, {}, {}, {}, {}
    actions_all, warnings = [], []
    for code in fund_codes or ():
        try:
            rec = fund_list.loc[code] if code in fund_list.index else None
            names[code], ftype = (
                (rec["基金简称"], str(rec.get("基金类型", "")))
                if rec is not None
                else (f"{code} (名称未找到)", "")
            )
            nav = _get_fund_nav(code, ftype)
            daily_fund[code] = nav
            q = nav.attrs.get("return_quality")
            quality_map[code] = (
                q
                if isinstance(q, ReturnQuality)
                else ReturnQuality(
                    status="unsupported",
                    corporate_action_coverage_complete=False,
                    availability_quality="inferred",
                )
            )
            acts = tuple(nav.attrs.get("corporate_actions", ()))
            raw_responses[code] = dict(
                nav.attrs.get("corporate_action_source_responses", {})
            )
            actions_all.extend(acts)
            daily_tr[code] = reconstruct_total_return_index(nav, acts)
        except Exception as exc:
            raise FundNavUnavailableError(
                f"获取基金 {code} 的净值数据时发生错误: {exc}"
            ) from exc

    df, daily_df, daily_tr_df, hist_raw = apply_history_proxies_to_loaded_data(
        daily_fund, daily_tr, history_proxies, end_date
    )
    anchor_codes: list[str] = []
    synth_rf_only = False
    if not df.empty:
        valid_cols = [c for c in df.columns if pd.notna(df[c].first_valid_index())]
        req_anchors = (
            [c for c in align_codes if c in valid_cols]
            if align_codes is not None
            else valid_cols
        )
        if (
            align_codes is not None
            and not req_anchors
            and risk_free_rate is not None
            and start_date is not None
            and end_date is not None
        ):
            synth_rf_only = True
            user_start = actual_start = pd.to_datetime(start_date)
            user_end = actual_end = pd.to_datetime(end_date)
        else:
            anchor_codes = req_anchors or valid_cols
            latest_start = max(df[c].first_valid_index() for c in anchor_codes)
            d_cols = [c for c in anchor_codes if c in daily_df.columns]
            anchor_end = (
                daily_df[d_cols].dropna(how="all").index.max()
                if d_cols
                else daily_df.index.max()
            )
            anchor_end = daily_df.index.max() if pd.isna(anchor_end) else anchor_end
            user_start, user_end = (
                pd.to_datetime(start_date) if start_date else latest_start,
                pd.to_datetime(end_date) if end_date else anchor_end,
            )
            actual_start, actual_end = (
                max(latest_start, user_start),
                min(user_end, anchor_end),
            )
    else:
        if not start_date or not end_date:
            raise InvalidInputError("当没有选择基金时，必须提供开始和结束日期。")
        user_start = actual_start = pd.to_datetime(start_date)
        user_end = actual_end = pd.to_datetime(end_date)
        df = pd.DataFrame(
            index=pd.date_range(start=actual_start, end=actual_end, freq="ME")
        )
        daily_df = pd.DataFrame(
            index=pd.bdate_range(start=actual_start, end=actual_end)
        )
        daily_tr_df = pd.DataFrame(index=daily_df.index)

    if risk_free_rate is not None:
        if risk_free_rate <= -1:
            raise InvalidInputError("risk_free_rate must be greater than -1")
        d_cols = (
            [c for c in anchor_codes if c in daily_df.columns]
            if align_codes is not None and anchor_codes
            else []
        )
        rf_idx = (
            pd.bdate_range(start=actual_start, end=actual_end)
            if (synth_rf_only or daily_df.empty)
            else (
                daily_df[d_cols].dropna(how="all").index if d_cols else daily_df.index
            )
        )
        daily_rf = pd.Series(
            (1.0 + risk_free_rate) ** ((rf_idx - actual_start).days / 365.25),
            index=rf_idx,
            dtype=float,
        )
        monthly_rf = daily_rf.resample("ME").last()
        if synth_rf_only:
            daily_df, daily_tr_df, df = (
                daily_df.reindex(rf_idx),
                daily_tr_df.reindex(rf_idx),
                df.reindex(monthly_rf.index),
            )
        daily_df["RiskFree"] = daily_tr_df["RiskFree"] = daily_fund["RiskFree"] = (
            daily_rf
        )
        df["RiskFree"] = monthly_rf
        if align_codes is not None:
            anchor_codes = [*anchor_codes, "RiskFree"]
        quality_map["RiskFree"] = ReturnQuality(
            status="verified",
            corporate_action_coverage_complete=True,
            reconciliation_tolerance=0.0,
            availability_quality="observed",
        )
        names["RiskFree"] = "无风险资产"

    if actual_start > user_start and fund_codes:
        warnings.append(
            f"注意：部分基金在您选择的开始日期 {user_start.strftime('%Y-%m-%d')} 尚未成立，实际回测已从 {actual_start.strftime('%Y-%m-%d')} 开始。"
        )
    if actual_start >= actual_end:
        raise InvalidInputError("在指定的时间范围内，所选基金没有重叠的交易日。")

    drop_subset = anchor_codes if align_codes is not None and anchor_codes else None
    df_proc = df.loc[actual_start:actual_end].ffill().dropna(subset=drop_subset)
    daily_win, daily_tr_win = (
        daily_df.loc[actual_start:actual_end],
        daily_tr_df.loc[actual_start:actual_end],
    )
    if align_codes is not None and (
        d_cols := [c for c in anchor_codes if c in daily_win.columns]
    ):
        a_idx = daily_win[d_cols].dropna(how="all").index
        daily_win, daily_tr_win = daily_win.reindex(a_idx), daily_tr_win.reindex(a_idx)
    daily_proc, daily_tr_proc = (
        daily_win.ffill().dropna(subset=drop_subset),
        daily_tr_win.ffill().dropna(subset=drop_subset),
    )
    if df_proc.empty:
        raise InvalidInputError("数据处理后为空，无法进行分析。")

    if fund_codes and not daily_proc.empty:
        win_end = max(pd.Timestamp(actual_end), pd.Timestamp(df_proc.index[-1]))
        for code in fund_codes:
            nav = daily_fund.get(code)
            if nav is None or not (
                quality_map[code].status == "partial"
                and nav.attrs.get("total_return_reconciled") is True
                and nav.attrs.get("total_return_coverage_complete") is True
            ):
                continue
            cs = (
                daily_proc[code].dropna()
                if code in daily_proc.columns
                else pd.Series(dtype=float)
            )
            c_start = (
                pd.Timestamp(user_start)
                if start_date is not None
                else pd.Timestamp(cs.index[0] if not cs.empty else daily_proc.index[0])
            )
            if all(
                (
                    a.record_date is not None
                    and a.ex_date is not None
                    and a.payment_date is not None
                )
                or _dist_outside_window(a, c_start, win_end)
                for a in nav.attrs.get("corporate_actions", ())
                if a.kind == "cash_distribution"
            ):
                quality_map[code] = replace(
                    quality_map[code],
                    status="reconciled",
                    corporate_action_coverage_complete=True,
                )

    if align_codes is not None and anchor_codes:
        df_proc.attrs["alignment_codes"] = tuple(anchor_codes)
    snap_prices, quality_map = cutoff_histories(
        daily_fund, quality_map, actual_start, actual_end
    )
    df_proc.attrs.update(
        history_window_raw=history_window_raw(hist_raw, daily_tr_df, df_proc.index[0]),
        daily_nav=daily_proc,
        daily_total_return=daily_tr_proc,
        daily_total_return_observed=daily_tr_win,
        monthly_total_return=daily_tr_proc.resample("ME").last(),
        corporate_actions=tuple(actions_all),
        return_quality=quality_map,
        corporate_action_source_responses=raw_responses,
        market_snapshot=build_market_snapshot(
            price_series=snap_prices,
            observed_nav_dates=True,
            corporate_actions=actions_all,
            return_quality=quality_map,
            source="akshare:eastmoney",
            fetched_at=datetime.now(timezone.utc),
        ),
    )
    return df_proc, names, warnings


def estimation_total_return_nav(
    df_nav: pd.DataFrame,
    *,
    allow_degraded_research: bool = False,
    required_codes: Sequence[str] | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    quality, monthly_tr = (
        df_nav.attrs.get("return_quality"),
        df_nav.attrs.get("monthly_total_return"),
    )
    if quality is None or monthly_tr is None:
        return df_nav.copy(), []
    degraded = sorted(
        c
        for c, q in quality.items()
        if q.status not in {"verified", "reconciled"}
        or not q.corporate_action_coverage_complete
    )
    req_set = (
        {str(c) for c in required_codes} if required_codes is not None else set(quality)
    )
    blocking, non_blocking = (
        [c for c in degraded if c in req_set],
        [c for c in degraded if c not in req_set],
    )
    if blocking and not allow_degraded_research:
        raise ValueError(
            "total-return data quality blocks frontier and historical estimates: "
            + ", ".join(blocking)
        )
    warns = [
        *(
            ["降级研究结果：以下基金的公司行为数据不完整：" + ", ".join(blocking)]
            if blocking
            else []
        ),
        *(
            [
                "已退出且零持仓的基金收益数据不完整（不影响本次活跃资产回测）："
                + ", ".join(non_blocking)
            ]
            if non_blocking
            else []
        ),
    ]
    drop_src = df_nav.attrs.get("alignment_codes") or required_codes
    result = monthly_tr.reindex(index=df_nav.index, columns=df_nav.columns).dropna(
        subset=[c for c in drop_src if c in df_nav.columns] if drop_src else None
    )
    if result.empty:
        raise ValueError("total-return series is empty after alignment")
    return result, warns
