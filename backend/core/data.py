from dataclasses import replace
import math
import re
import time
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

import akshare as ak
import numpy as np
import pandas as pd
import requests
from fastapi import HTTPException

from core.domain import CorporateAction, ReturnQuality
from core.market_data import build_market_snapshot, reconstruct_total_return_index

FUND_LIST_CACHE = None
MONEY_FUND_NAV_CACHE = {}
MONEY_FUND_NAV_CACHE_TTL_SECONDS = 6 * 60 * 60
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


def _get_fund_list() -> pd.DataFrame:
    global FUND_LIST_CACHE
    if FUND_LIST_CACHE is None:
        try:
            print("Initializing fund list cache...")
            FUND_LIST_CACHE = ak.fund_name_em()
            FUND_LIST_CACHE.set_index("基金代码", inplace=True)
            print("Fund list cache initialized.")
        except Exception as e:
            raise HTTPException(
                status_code=500, detail=f"Failed to initialize fund list cache: {e}"
            )
    return FUND_LIST_CACHE


def get_fund_names(fund_codes: List[str]) -> Dict[str, str]:
    fund_list = _get_fund_list()
    names = {}
    for code in dict.fromkeys(fund_codes):
        try:
            names[code] = str(fund_list.loc[code]["基金简称"])
        except KeyError:
            names[code] = f"{code} (名称未找到)"
    return names


def _fetch_with_retry(fetcher, code: str, max_retries: int = 5) -> pd.DataFrame:
    retry_delay = 1
    for attempt in range(max_retries):
        try:
            return fetcher()
        except _FundDataSchemaError:
            raise
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            print(
                f"Attempt {attempt + 1}/{max_retries} failed for {code}: {e}. "
                f"Retrying in {retry_delay}s..."
            )
            time.sleep(retry_delay)
            retry_delay *= 2


def _normalize_money_fund_history(rows: List[Any]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=MONEY_FUND_HISTORY_COLUMNS)

    if all(isinstance(row, dict) for row in rows):
        frame = pd.DataFrame.from_records(rows)
        required_raw_columns = {"FSRQ", "DWJZ", "LJJZ", "SGZT", "SHZT"}
        missing = sorted(required_raw_columns - set(frame.columns))
        if missing:
            raise _FundDataSchemaError(
                "货币基金接口返回缺少字段: " + ", ".join(missing)
            )
        normalized = frame.rename(
            columns={
                "FSRQ": "净值日期",
                "DWJZ": "每万份收益",
                "LJJZ": "7日年化收益率",
                "SGZT": "申购状态",
                "SHZT": "赎回状态",
            }
        )[MONEY_FUND_HISTORY_COLUMNS].copy()
    else:
        if not all(isinstance(row, (list, tuple)) for row in rows):
            raise _FundDataSchemaError("货币基金接口返回记录格式无法识别")
        frame = pd.DataFrame(rows)
        if frame.shape[1] < 9:
            raise _FundDataSchemaError(f"货币基金接口返回列数不足: {frame.shape[1]}")
        # Older AKShare versions consumed positional rows.  The provider has
        # added fields over time, but these five positions remain stable.
        normalized = frame.iloc[:, [0, 1, 2, 7, 8]].copy()
        normalized.columns = MONEY_FUND_HISTORY_COLUMNS

    parsed_dates = pd.to_datetime(normalized["净值日期"], errors="coerce")
    normalized["净值日期"] = parsed_dates
    normalized["每万份收益"] = pd.to_numeric(normalized["每万份收益"], errors="coerce")
    normalized["7日年化收益率"] = pd.to_numeric(
        normalized["7日年化收益率"], errors="coerce"
    )
    valid_dates_frame = normalized.dropna(subset=["净值日期"])
    if not valid_dates_frame.empty:
        grouped = valid_dates_frame.groupby("净值日期", sort=True)["每万份收益"]
        conflict_dates = []
        for dt_value, values in grouped:
            non_null = values.dropna().to_numpy(dtype=float)
            if (
                len(non_null) >= 2
                and float(np.max(non_null) - np.min(non_null)) > 1e-12
            ):
                conflict_dates.append(pd.Timestamp(dt_value).strftime("%Y-%m-%d"))
        if conflict_dates:
            raise ValueError(
                "货币基金历史收益存在同日冲突记录: " + ", ".join(conflict_dates[:5])
            )
    normalized.sort_values("净值日期", inplace=True, ignore_index=True)
    normalized = normalized.drop_duplicates(
        subset=["净值日期", "每万份收益"], keep="first"
    ).reset_index(drop=True)
    normalized["净值日期"] = pd.to_datetime(
        normalized["净值日期"], errors="coerce"
    ).dt.date
    return normalized


def _fetch_money_fund_history(code: str) -> pd.DataFrame:
    """Fetch money-fund history without AKShare's fixed-width row mapping."""

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/80.0.3987.149 Safari/537.36"
        ),
        "Referer": f"https://fundf10.eastmoney.com/jjjz_{code}.html",
        "Host": "api.fund.eastmoney.com",
    }

    def fetch_page(page: int) -> dict:
        response = requests.get(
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
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise _FundDataSchemaError("货币基金接口返回不是 JSON 对象")
        return payload

    def extract_rows(payload: dict) -> List[Any]:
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

    first_payload = fetch_page(1)
    first_rows = extract_rows(first_payload)
    try:
        total_count = int(first_payload.get("TotalCount") or 0)
    except (TypeError, ValueError) as exc:
        raise _FundDataSchemaError("货币基金接口 TotalCount 字段格式无法识别") from exc

    if not first_rows:
        if total_count > 0:
            raise _FundDataSchemaError("货币基金接口返回总数但第一页为空")
        return _normalize_money_fund_history([])

    rows = list(first_rows)
    total_pages = max(1, math.ceil(total_count / MONEY_FUND_PAGE_SIZE))
    for page in range(2, total_pages + 1):
        rows.extend(extract_rows(fetch_page(page)))

    return _normalize_money_fund_history(rows)


def _build_money_fund_nav(fund_history: pd.DataFrame) -> pd.Series:
    required_columns = {"净值日期", "每万份收益"}
    if fund_history.empty or not required_columns.issubset(fund_history.columns):
        raise ValueError("货币基金历史收益数据为空或缺少每万份收益字段")

    dates = pd.to_datetime(fund_history["净值日期"], errors="coerce")
    income_per_10k = pd.to_numeric(fund_history["每万份收益"], errors="coerce")
    daily_returns = income_per_10k / 10000.0
    valid = dates.notna() & daily_returns.notna()
    if not valid.any():
        raise ValueError("货币基金历史收益数据中没有可用记录")

    valid_frame = pd.DataFrame(
        {
            "date": dates.loc[valid].values,
            "ret": daily_returns.loc[valid].to_numpy(dtype=float),
        }
    )
    conflict_dates = []
    for dt_value, grp in valid_frame.groupby("date", sort=True)["ret"]:
        vals = grp.to_numpy(dtype=float)
        if len(vals) >= 2 and float(np.max(vals) - np.min(vals)) > 1e-12:
            conflict_dates.append(pd.Timestamp(dt_value).strftime("%Y-%m-%d"))
    if conflict_dates:
        raise ValueError(
            "货币基金历史收益存在同日冲突记录: " + ", ".join(conflict_dates[:5])
        )
    deduped = (
        valid_frame.sort_values("date", kind="mergesort")
        .drop_duplicates(subset=["date"], keep="first")
        .reset_index(drop=True)
    )
    nav = pd.Series(
        (1.0 + deduped["ret"].to_numpy(dtype=float)).cumprod(),
        index=pd.DatetimeIndex(deduped["date"]),
        name="单位净值",
        dtype=float,
    )
    return nav


DEFAULT_NAV_DECIMAL_PLACES = 4


def _infer_series_precisions(
    raw_series: pd.Series,
    dates: pd.Series,
    field_name: str,
) -> tuple[pd.Series, str]:
    """Infer per-date rounding precision row by row, preserving text rows even in mixed columns."""
    parsed_dates = pd.to_datetime(dates, errors="coerce")
    numeric = pd.to_numeric(raw_series, errors="coerce")
    valid_mask = parsed_dates.notna() & numeric.notna()
    valid_dates = parsed_dates.loc[valid_mask]
    raw_valid = raw_series.loc[valid_mask]
    numeric_valid = numeric.loc[valid_mask]

    if valid_dates.empty:
        precision = 10.0 ** (-DEFAULT_NAV_DECIMAL_PLACES)
        return (
            pd.Series(dtype=float),
            f"{field_name}:assumed_default_{DEFAULT_NAV_DECIMAL_PLACES}dp:{precision:g}",
        )

    observed_numeric_digits = []
    for raw_value, num_value in zip(raw_valid, numeric_valid):
        if isinstance(raw_value, str):
            continue
        formatted = f"{float(num_value):.6f}".rstrip("0")
        if "." in formatted:
            observed_numeric_digits.append(len(formatted.partition(".")[2]))
    max_numeric_obs = max(observed_numeric_digits, default=0)
    if max_numeric_obs > DEFAULT_NAV_DECIMAL_PLACES:
        float_dp = min(6, max_numeric_obs)
        float_basis = (
            f"{field_name}:inferred_float_{float_dp}dp:{10.0 ** (-float_dp):g}"
        )
    else:
        float_dp = DEFAULT_NAV_DECIMAL_PLACES
        float_basis = (
            f"{field_name}:inferred_float_default_"
            f"{DEFAULT_NAV_DECIMAL_PLACES}dp:{10.0 ** (-float_dp):g}"
        )

    row_dps: list[int] = []
    text_row_count = 0
    inferred_row_count = 0
    for raw_value in raw_valid:
        if isinstance(raw_value, str):
            stripped = raw_value.strip()
            if "." in stripped:
                frac = stripped.partition(".")[2]
                if frac.isdigit() and len(frac) > 0:
                    row_dps.append(min(6, len(frac)))
                    text_row_count += 1
                    continue
        row_dps.append(float_dp)
        inferred_row_count += 1

    precisions = pd.Series(
        [10.0 ** (-dp) for dp in row_dps],
        index=valid_dates,
        dtype=float,
    ).sort_index()
    min_dp, max_dp = min(row_dps), max(row_dps)
    if inferred_row_count == 0:
        if min_dp == max_dp:
            p = 10.0 ** (-min_dp)
            basis = f"{field_name}:observed_text_{min_dp}dp:{p:g}"
        else:
            basis = f"{field_name}:observed_text_per_date_{min_dp}to{max_dp}dp"
    elif text_row_count == 0:
        basis = float_basis
    else:
        basis = f"{field_name}:mixed_text_and_float_per_date_{min_dp}to{max_dp}dp"
    return precisions, basis


def _distribution_per_share_with_precision(row) -> tuple[float, float, str]:
    """Normalize provider units explicitly and return (amount_per_share, rounding_precision, basis)."""
    for field, divisor in (
        ("每份分红", 1),
        ("每10份分红", 10),
        ("分红", 1),
        ("分红方案", 1),
    ):
        value = row.get(field)
        if value is None or pd.isna(value):
            continue
        amount = pd.to_numeric(value, errors="coerce")
        raw_amount_text = None
        if pd.isna(amount):
            match = re.fullmatch(
                r"\s*每\s*(\d+(?:\.\d+)?)?\s*份派现金\s*(\d+(?:\.\d+)?)\s*元\s*",
                str(value),
            )
            if not match:
                raise ValueError(f"无法解析分红字段 {field}: {value}")
            parsed_divisor = 1.0 if match[1] is None else float(match[1])
            if parsed_divisor <= 0:
                raise ValueError(f"无法解析分红字段 {field}: {value}")
            raw_amount_text = match[2]
            amount, divisor = float(match[2]), parsed_divisor
        elif isinstance(value, str):
            raw_amount_text = value.strip()

        per_share = float(amount) / divisor
        if not np.isfinite(per_share) or per_share < 0:
            raise ValueError(f"无效分红金额: {value}")

        if raw_amount_text is not None and "." in raw_amount_text:
            frac = raw_amount_text.partition(".")[2]
            if frac.isdigit() and len(frac) > 0:
                decimal_places = min(6, len(frac))
                precision = (10.0 ** (-decimal_places)) / divisor
                return (
                    per_share,
                    precision,
                    f"distribution:observed_text_{decimal_places}dp_div{divisor:g}:{precision:g}",
                )

        formatted = f"{float(amount):.6f}".rstrip("0")
        obs_dp = len(formatted.partition(".")[2]) if "." in formatted else 0
        decimal_places = min(6, max(DEFAULT_NAV_DECIMAL_PLACES, obs_dp))
        precision = (10.0 ** (-decimal_places)) / divisor
        return (
            per_share,
            precision,
            f"distribution:inferred_float_{decimal_places}dp_div{divisor:g}:{precision:g}",
        )
    raise ValueError("缺少每份或每10份分红金额")


def _distribution_per_share(row) -> float:
    """Normalize provider units explicitly; never interpret a ten-share payout as one."""
    amount, _, _ = _distribution_per_share_with_precision(row)
    return amount


def _parse_optional_action_date(
    row, *field_names: str
) -> tuple[pd.Timestamp | None, bool]:
    """Parse an explicit corporate-action date field without cross-filling other dates.

    Returns (timestamp_or_none, had_invalid_non_empty_value).
    """
    had_invalid = False
    for name in field_names:
        raw = row.get(name)
        if raw is None or pd.isna(raw):
            continue
        if isinstance(raw, str) and raw.strip() in {"", "--", "-"}:
            continue
        parsed = pd.to_datetime(raw, errors="coerce")
        if pd.notna(parsed):
            return pd.Timestamp(parsed), False
        had_invalid = True
    return None, had_invalid


def _get_fund_nav(code: str, fund_type: str) -> pd.Series:
    if "货币" in fund_type:
        cached = MONEY_FUND_NAV_CACHE.get(code)
        if cached is not None:
            cached_at, cached_nav = cached
            if time.time() - cached_at < MONEY_FUND_NAV_CACHE_TTL_SECONDS:
                return cached_nav.copy()

        fund_history = _fetch_with_retry(lambda: _fetch_money_fund_history(code), code)
        nav = _build_money_fund_nav(fund_history)
        nav.attrs["corporate_actions"] = ()
        nav.attrs["return_quality"] = ReturnQuality(
            status="verified",
            corporate_action_coverage_complete=True,
            reconciliation_tolerance=0.0,
            availability_quality="observed",
        )
        MONEY_FUND_NAV_CACHE[code] = (time.time(), nav.copy())
        return nav

    fund_history = _fetch_with_retry(
        lambda: ak.fund_open_fund_info_em(symbol=code, indicator="单位净值走势"),
        code,
    )
    required_columns = {"净值日期", "单位净值"}
    if fund_history.empty or not required_columns.issubset(fund_history.columns):
        raise ValueError("开放式基金净值数据为空或字段不完整")

    unit_nav_precisions, unit_nav_precision_basis = _infer_series_precisions(
        fund_history["单位净值"], fund_history["净值日期"], "unit_nav"
    )
    fund_history["净值日期"] = pd.to_datetime(fund_history["净值日期"], errors="coerce")
    nav = pd.to_numeric(fund_history["单位净值"], errors="coerce")
    nav.index = fund_history["净值日期"]
    nav = nav.dropna().sort_index()

    actions: list[CorporateAction] = []
    distribution_precisions: list[tuple[CorporateAction, float, str]] = []
    raw_action_responses: dict[str, list[dict[str, Any]]] = {}
    total_return_coverage_complete = True
    distribution_dates_complete = True
    quality_warnings = []
    observed_at = datetime.now(timezone.utc)
    for indicator, kind in (
        ("分红送配详情", "cash_distribution"),
        ("拆分详情", "split"),
    ):
        try:
            frame = _fetch_with_retry(
                lambda indicator=indicator: ak.fund_open_fund_info_em(
                    symbol=code, indicator=indicator
                ),
                code,
                max_retries=2,
            )
            raw_action_responses[indicator] = frame.to_dict(orient="records")
        except Exception as exc:
            total_return_coverage_complete = False
            quality_warnings.append(f"{indicator} fetch: {type(exc).__name__}: {exc}")
            continue

        for row_idx, (_, row) in enumerate(frame.iterrows()):
            try:
                if kind == "cash_distribution":
                    ex_date, ex_invalid = _parse_optional_action_date(row, "除息日")
                    record_date, rec_invalid = _parse_optional_action_date(
                        row, "权益登记日"
                    )
                    payment_date, pay_invalid = _parse_optional_action_date(
                        row, "分红发放日", "红利发放日"
                    )
                    if ex_date is None:
                        total_return_coverage_complete = False
                        reason = "invalid ex_date" if ex_invalid else "missing ex_date"
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                        continue
                    if record_date is None:
                        distribution_dates_complete = False
                        reason = (
                            "invalid record_date"
                            if rec_invalid
                            else "missing record_date"
                        )
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                    if payment_date is None:
                        distribution_dates_complete = False
                        reason = (
                            "invalid payment_date"
                            if pay_invalid
                            else "missing payment_date"
                        )
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                    amount, dist_precision, dist_basis = (
                        _distribution_per_share_with_precision(row)
                    )
                    action = CorporateAction(
                        asset_code=code,
                        kind="cash_distribution",
                        record_date=record_date,
                        ex_date=ex_date,
                        payment_date=payment_date,
                        cash_per_share=float(amount),
                        source="akshare:eastmoney",
                        observed_at=observed_at,
                    )
                    actions.append(action)
                    distribution_precisions.append((action, dist_precision, dist_basis))
                else:
                    split_date, split_invalid = _parse_optional_action_date(
                        row, "拆分折算日", "除息日"
                    )
                    if split_date is None:
                        total_return_coverage_complete = False
                        reason = (
                            "invalid split_date"
                            if split_invalid
                            else "missing split_date"
                        )
                        quality_warnings.append(f"{indicator} row {row_idx}: {reason}")
                        continue
                    ratio = pd.to_numeric(
                        row.get("拆分比例", row.get("折算比例")), errors="coerce"
                    )
                    if pd.isna(ratio) or float(ratio) <= 0:
                        total_return_coverage_complete = False
                        quality_warnings.append(
                            f"{indicator} row {row_idx}: invalid split_ratio"
                        )
                        continue
                    actions.append(
                        CorporateAction(
                            asset_code=code,
                            kind="split",
                            ex_date=split_date,
                            split_ratio=float(ratio),
                            source="akshare:eastmoney",
                            observed_at=observed_at,
                        )
                    )
            except Exception as exc:
                total_return_coverage_complete = False
                quality_warnings.append(
                    f"{indicator} row {row_idx}: {type(exc).__name__}: {exc}"
                )

    reconciliation_error = None
    reconciliation_tolerance = None
    reconciliation_error_unit = "per_share_nav_absolute"
    precision_basis_items: list[str] = [unit_nav_precision_basis]
    all_dates_within_bound = False
    try:
        cumulative_frame = _fetch_with_retry(
            lambda: ak.fund_open_fund_info_em(symbol=code, indicator="累计净值走势"),
            code,
            max_retries=2,
        )
        raw_action_responses["累计净值走势"] = cumulative_frame.to_dict(
            orient="records"
        )
        if {"净值日期", "累计净值"}.issubset(cumulative_frame.columns):
            cumulative_precisions, cumulative_precision_basis = (
                _infer_series_precisions(
                    cumulative_frame["累计净值"],
                    cumulative_frame["净值日期"],
                    "cumulative_nav",
                )
            )
            precision_basis_items.append(cumulative_precision_basis)
            cumulative = pd.Series(
                pd.to_numeric(cumulative_frame["累计净值"], errors="coerce").values,
                index=pd.to_datetime(cumulative_frame["净值日期"], errors="coerce"),
            ).dropna()
            # Cumulative NAV adds cash distributions; it is not a reinvested
            # total-return index. Split-adjusted vendor conventions require a
            # separate reference and must not be silently guessed here.
            if any(action.kind == "split" for action in actions):
                total_return_coverage_complete = False
            reconstructed = nav.copy()
            for action in actions:
                if action.kind == "cash_distribution" and action.ex_date is not None:
                    reconstructed.loc[reconstructed.index >= action.ex_date] += (
                        action.cash_per_share
                    )
            aligned = pd.concat(
                [reconstructed.rename("rebuilt"), cumulative.rename("vendor")],
                axis=1,
                join="inner",
            ).dropna()
            if len(aligned) >= 2 and (aligned["vendor"] > 0).all():
                # Align the historical dividend offset before the first
                # available observation without altering return conventions.
                first_aligned_date = aligned.index[0]
                aligned["rebuilt"] += (
                    aligned["vendor"].iloc[0] - aligned["rebuilt"].iloc[0]
                )
                abs_error = (aligned["rebuilt"] - aligned["vendor"]).abs()
                # Each aligned date t compares (nav[t] - nav[t0]) + sum(dist) vs
                # (vendor[t] - vendor[t0]). Half-ULP rounding on nav[t0], nav[t],
                # vendor[t0], vendor[t], and each post-t0 distribution yields the
                # per-observation absolute bound below.
                unit_p = unit_nav_precisions.reindex(aligned.index)
                cum_p = cumulative_precisions.reindex(aligned.index)
                abs_bound = (
                    0.5 * float(unit_p.iloc[0])
                    + 0.5 * unit_p
                    + 0.5 * float(cum_p.iloc[0])
                    + 0.5 * cum_p
                    + 1e-12
                )
                seen_dist_bases: set[str] = set()
                for action, dist_precision, dist_basis in distribution_precisions:
                    if (
                        action.ex_date is not None
                        and not pd.isna(action.ex_date)
                        and action.ex_date > first_aligned_date
                    ):
                        abs_bound.loc[abs_bound.index >= action.ex_date] += (
                            0.5 * dist_precision
                        )
                        seen_dist_bases.add(dist_basis)
                precision_basis_items.extend(sorted(seen_dist_bases))

                utilization = abs_error / abs_bound
                worst_date = utilization.idxmax()
                reconciliation_error = float(abs_error.loc[worst_date])
                reconciliation_tolerance = float(abs_bound.loc[worst_date])
                all_dates_within_bound = bool((abs_error <= abs_bound).all())
        else:
            total_return_coverage_complete = False
    except Exception:
        total_return_coverage_complete = False

    total_return_reconciled = bool(
        total_return_coverage_complete
        and all_dates_within_bound
        and reconciliation_error is not None
        and reconciliation_tolerance is not None
        and reconciliation_error <= reconciliation_tolerance
    )
    coverage_complete = total_return_coverage_complete and distribution_dates_complete
    reconciled = bool(coverage_complete and total_return_reconciled)
    nav.attrs["total_return_coverage_complete"] = total_return_coverage_complete
    nav.attrs["total_return_reconciled"] = total_return_reconciled
    nav.attrs["corporate_actions"] = tuple(actions)
    nav.attrs["corporate_action_source_responses"] = raw_action_responses
    nav.attrs["return_quality"] = ReturnQuality(
        status="reconciled" if reconciled else "partial",
        corporate_action_coverage_complete=coverage_complete,
        reconciliation_error=reconciliation_error,
        reconciliation_tolerance=reconciliation_tolerance,
        availability_quality="observed",
        warnings=tuple(quality_warnings),
        reconciliation_error_unit=reconciliation_error_unit,
        reconciliation_precision_basis=tuple(precision_basis_items),
    )
    return nav


def _distribution_completed_before(
    action: CorporateAction, window_start: pd.Timestamp
) -> bool:
    if action.kind != "cash_distribution":
        return False
    if action.ex_date is None or action.payment_date is None:
        return False
    settlement = (
        max(action.payment_date, action.confirmation_date)
        if action.confirmation_date is not None
        else action.payment_date
    )
    if max(action.ex_date, settlement) > window_start:
        return False
    if action.record_date is not None and action.record_date > window_start:
        return False
    return True


def _distribution_starts_after(
    action: CorporateAction, window_end: pd.Timestamp
) -> bool:
    if action.kind != "cash_distribution":
        return False
    if action.record_date is None or action.ex_date is None:
        return False
    if min(action.record_date, action.ex_date) <= window_end:
        return False
    if action.payment_date is not None and action.payment_date <= window_end:
        return False
    if action.confirmation_date is not None and action.confirmation_date <= window_end:
        return False
    return True


def get_fund_data(
    fund_codes: List[str],
    start_date: Optional[date],
    end_date: Optional[date],
    risk_free_rate: Optional[float],
    *,
    align_codes: Optional[Sequence[str]] = None,
) -> (pd.DataFrame, Dict[str, str], List[str]):
    fund_list = _get_fund_list()

    fund_data = {}
    daily_fund_data = {}
    daily_total_return_data = {}
    corporate_actions: list[CorporateAction] = []
    return_quality: dict[str, ReturnQuality] = {}
    raw_action_responses: dict[str, dict[str, list[dict[str, Any]]]] = {}
    fund_names = {}
    warnings = []
    if fund_codes:
        for code in fund_codes:
            try:
                try:
                    fund_record = fund_list.loc[code]
                    fund_names[code] = fund_record["基金简称"]
                    fund_type = str(fund_record.get("基金类型", ""))
                except KeyError:
                    fund_names[code] = f"{code} (名称未找到)"
                    fund_type = ""

                fund_nav = _get_fund_nav(code, fund_type)
                daily_fund_data[code] = fund_nav
                fund_data[code] = fund_nav.resample("ME").last()
                quality = fund_nav.attrs.get("return_quality")
                if not isinstance(quality, ReturnQuality):
                    quality = ReturnQuality(
                        status="unsupported",
                        corporate_action_coverage_complete=False,
                        availability_quality="inferred",
                    )
                actions = tuple(fund_nav.attrs.get("corporate_actions", ()))
                return_quality[code] = quality
                raw_action_responses[code] = dict(
                    fund_nav.attrs.get("corporate_action_source_responses", {})
                )
                corporate_actions.extend(actions)
                daily_total_return_data[code] = reconstruct_total_return_index(
                    fund_nav, actions
                )

            except Exception as e:
                raise HTTPException(
                    status_code=400, detail=f"获取基金 {code} 的净值数据时发生错误: {e}"
                )

    df = pd.DataFrame(fund_data)
    df = df.sort_index()
    daily_df = pd.DataFrame(daily_fund_data).sort_index()
    daily_total_return_df = pd.DataFrame(daily_total_return_data).sort_index()

    anchor_codes: list[str] = []
    synthetic_risk_free_only = False
    if not df.empty:
        valid_cols = [c for c in df.columns if pd.notna(df[c].first_valid_index())]
        if align_codes is not None:
            requested_anchors = [c for c in align_codes if c in valid_cols]
            if (
                not requested_anchors
                and risk_free_rate is not None
                and start_date is not None
                and end_date is not None
            ):
                synthetic_risk_free_only = True
                anchor_codes = []
                user_start = pd.to_datetime(start_date)
                user_end = pd.to_datetime(end_date)
                actual_start, actual_end = user_start, user_end
            else:
                anchor_codes = requested_anchors or valid_cols
        else:
            anchor_codes = valid_cols
        if not synthetic_risk_free_only:
            latest_start_date = max(df[c].first_valid_index() for c in anchor_codes)
            daily_anchor_cols = [c for c in anchor_codes if c in daily_df.columns]
            anchor_daily_end = (
                daily_df[daily_anchor_cols].dropna(how="all").index.max()
                if daily_anchor_cols
                else daily_df.index.max()
            )
            if pd.isna(anchor_daily_end):
                anchor_daily_end = daily_df.index.max()
            user_start = pd.to_datetime(start_date) if start_date else latest_start_date
            user_end = pd.to_datetime(end_date) if end_date else anchor_daily_end
            actual_start = max(latest_start_date, user_start)
            actual_end = min(user_end, anchor_daily_end)
    else:
        if not start_date or not end_date:
            raise HTTPException(
                status_code=400, detail="当没有选择基金时，必须提供开始和结束日期。"
            )
        user_start = pd.to_datetime(start_date)
        user_end = pd.to_datetime(end_date)
        actual_start, actual_end = user_start, user_end
        df = pd.DataFrame(
            index=pd.date_range(start=actual_start, end=actual_end, freq="ME")
        )
        daily_df = pd.DataFrame(
            index=pd.bdate_range(start=actual_start, end=actual_end)
        )
        daily_total_return_df = pd.DataFrame(index=daily_df.index)

    if risk_free_rate is not None:
        if risk_free_rate <= -1:
            raise HTTPException(
                status_code=400, detail="risk_free_rate must be greater than -1"
            )
        # Single calendar-day compounding convention (actual days / 365.25),
        # sampled into monthly NAV from the exact same daily series so daily
        # and monthly valuations agree on every valuation date.
        if synthetic_risk_free_only:
            rf_daily_index = pd.bdate_range(start=actual_start, end=actual_end)
            elapsed_years = (rf_daily_index - actual_start).days / 365.25
            daily_rf_nav = pd.Series(
                (1.0 + risk_free_rate) ** elapsed_years,
                index=rf_daily_index,
                dtype=float,
            )
            monthly_rf_nav = daily_rf_nav.resample("ME").last()
            daily_df = daily_df.reindex(rf_daily_index)
            daily_total_return_df = daily_total_return_df.reindex(rf_daily_index)
            df = df.reindex(monthly_rf_nav.index)
            daily_df["RiskFree"] = daily_rf_nav
            daily_total_return_df["RiskFree"] = daily_rf_nav
            df["RiskFree"] = monthly_rf_nav
        else:
            if align_codes is not None and anchor_codes:
                anchor_daily_cols = [c for c in anchor_codes if c in daily_df.columns]
                rf_daily_index = (
                    daily_df[anchor_daily_cols].dropna(how="all").index
                    if anchor_daily_cols
                    else pd.bdate_range(start=actual_start, end=actual_end)
                )
            else:
                rf_daily_index = (
                    daily_df.index
                    if not daily_df.empty
                    else pd.bdate_range(start=actual_start, end=actual_end)
                )
            elapsed_years = (rf_daily_index - actual_start).days / 365.25
            daily_rf_nav = pd.Series(
                (1.0 + risk_free_rate) ** elapsed_years,
                index=rf_daily_index,
                dtype=float,
            )
            daily_df["RiskFree"] = daily_rf_nav
            daily_total_return_df["RiskFree"] = daily_rf_nav
            df["RiskFree"] = daily_rf_nav.resample("ME").last()
        if align_codes is not None:
            anchor_codes = [*anchor_codes, "RiskFree"]
        return_quality["RiskFree"] = ReturnQuality(
            status="verified",
            corporate_action_coverage_complete=True,
            reconciliation_tolerance=0.0,
            availability_quality="observed",
        )
        fund_names["RiskFree"] = "无风险资产"

    if actual_start > user_start and fund_codes:
        warnings.append(
            f"注意：部分基金在您选择的开始日期 {user_start.strftime('%Y-%m-%d')} 尚未成立，实际回测已从 {actual_start.strftime('%Y-%m-%d')} 开始。"
        )

    if actual_start >= actual_end:
        raise HTTPException(
            status_code=400, detail="在指定的时间范围内，所选基金没有重叠的交易日。"
        )

    df_filtered = df.loc[actual_start:actual_end]
    drop_subset = anchor_codes if align_codes is not None and anchor_codes else None
    df_processed = df_filtered.ffill().dropna(subset=drop_subset)
    daily_window = daily_df.loc[actual_start:actual_end]
    daily_total_return_window = daily_total_return_df.loc[actual_start:actual_end]
    if align_codes is not None and anchor_codes:
        anchor_daily_cols = [c for c in anchor_codes if c in daily_window.columns]
        if anchor_daily_cols:
            anchor_daily_index = daily_window[anchor_daily_cols].dropna(how="all").index
            daily_window = daily_window.reindex(anchor_daily_index)
            daily_total_return_window = daily_total_return_window.reindex(
                anchor_daily_index
            )
    daily_processed = daily_window.ffill().dropna(subset=drop_subset)
    daily_total_return_processed = daily_total_return_window.ffill().dropna(
        subset=drop_subset
    )

    if df_processed.empty:
        raise HTTPException(status_code=400, detail="数据处理后为空，无法进行分析。")

    if fund_codes and not daily_processed.empty:
        window_end = max(pd.Timestamp(actual_end), pd.Timestamp(df_processed.index[-1]))
        for code in fund_codes:
            fund_nav = daily_fund_data.get(code)
            if fund_nav is None:
                continue
            code_series = (
                daily_processed[code].dropna()
                if code in daily_processed.columns
                else pd.Series(dtype=float)
            )
            code_window_start = (
                pd.Timestamp(user_start)
                if start_date is not None
                else (
                    pd.Timestamp(code_series.index[0])
                    if not code_series.empty
                    else pd.Timestamp(daily_processed.index[0])
                )
            )
            if (
                return_quality[code].status == "partial"
                and fund_nav.attrs.get("total_return_reconciled") is True
                and fund_nav.attrs.get("total_return_coverage_complete") is True
            ):
                actions = fund_nav.attrs.get("corporate_actions", ())
                in_window_complete = all(
                    (
                        action.record_date is not None
                        and action.ex_date is not None
                        and action.payment_date is not None
                    )
                    or _distribution_completed_before(action, code_window_start)
                    or _distribution_starts_after(action, window_end)
                    for action in actions
                    if action.kind == "cash_distribution"
                )
                if in_window_complete:
                    return_quality[code] = replace(
                        return_quality[code],
                        status="reconciled",
                        corporate_action_coverage_complete=True,
                    )

    if align_codes is not None and anchor_codes:
        df_processed.attrs["alignment_codes"] = tuple(anchor_codes)
    df_processed.attrs["daily_nav"] = daily_processed
    df_processed.attrs["daily_total_return"] = daily_total_return_processed
    df_processed.attrs["daily_total_return_observed"] = daily_total_return_window
    df_processed.attrs["monthly_total_return"] = daily_total_return_processed.resample(
        "ME"
    ).last()
    df_processed.attrs["corporate_actions"] = tuple(corporate_actions)
    df_processed.attrs["return_quality"] = return_quality
    df_processed.attrs["corporate_action_source_responses"] = raw_action_responses
    snapshot_price_series = {}
    for code in daily_processed.columns:
        col_series = daily_processed[code].dropna()
        if col_series.empty and code in daily_fund_data:
            col_series = daily_fund_data[code].dropna()
        snapshot_price_series[code] = col_series
    df_processed.attrs["market_snapshot"] = build_market_snapshot(
        price_series=snapshot_price_series,
        corporate_actions=corporate_actions,
        return_quality=return_quality,
        source="akshare:eastmoney",
        fetched_at=datetime.now(timezone.utc),
        available_at={
            code: datetime.now(timezone.utc) for code in daily_processed.columns
        },
    )
    return df_processed, fund_names, warnings


def apply_fund_fee_drag(
    df_nav: pd.DataFrame, fund_fees: Dict[str, float]
) -> pd.DataFrame:
    monthly_returns = df_nav.pct_change(fill_method=None).dropna(how="all")
    for code in monthly_returns.columns:
        if code == "RiskFree":
            continue
        monthly_returns[code] -= fund_fees.get(code, 0.0) / 12
    dragged = (1 + monthly_returns).cumprod()
    if not df_nav.empty:
        anchor = pd.DataFrame(
            [np.ones(len(df_nav.columns))],
            index=[df_nav.index[0]],
            columns=df_nav.columns,
        )
        dragged = pd.concat([anchor, dragged])
    return dragged


def prepare_nav_for_analysis(
    df_nav: pd.DataFrame,
    fund_fees: Dict[str, float],
    *,
    apply_fund_fees_to_history: bool,
) -> pd.DataFrame:
    if apply_fund_fees_to_history:
        return apply_fund_fee_drag(df_nav, fund_fees)
    return df_nav.copy()


def estimation_total_return_nav(
    df_nav: pd.DataFrame,
    *,
    allow_degraded_research: bool = False,
    required_codes: Optional[Sequence[str]] = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Return the economic-return series and enforce its quality gate.

    Synthetic frames used by core callers may have no provider metadata. Real
    provider frames always carry ``return_quality`` and must pass this gate.
    """

    quality = df_nav.attrs.get("return_quality")
    monthly_total_return = df_nav.attrs.get("monthly_total_return")
    if quality is None or monthly_total_return is None:
        return df_nav.copy(), []
    degraded_all = sorted(
        code
        for code, item in quality.items()
        if item.status not in {"verified", "reconciled"}
        or not item.corporate_action_coverage_complete
    )
    required_set = (
        {str(code) for code in required_codes}
        if required_codes is not None
        else set(quality.keys())
    )
    blocking_degraded = [code for code in degraded_all if code in required_set]
    non_blocking_degraded = [code for code in degraded_all if code not in required_set]
    if blocking_degraded and not allow_degraded_research:
        raise ValueError(
            "total-return data quality blocks frontier and historical estimates: "
            + ", ".join(blocking_degraded)
        )
    warnings = []
    if blocking_degraded:
        warnings.append(
            "降级研究结果：以下基金的公司行为数据不完整："
            + ", ".join(blocking_degraded)
        )
    if non_blocking_degraded:
        warnings.append(
            "已退出且零持仓的基金收益数据不完整（不影响本次活跃资产回测）："
            + ", ".join(non_blocking_degraded)
        )
    # A partial current month is labeled with a future month-end by resample.
    # Estimate only on the same completed periods available to execution.
    align_subset = df_nav.attrs.get("alignment_codes")
    drop_source = align_subset if align_subset else required_codes
    drop_cols = [c for c in drop_source if c in df_nav.columns] if drop_source else None
    result = monthly_total_return.reindex(
        index=df_nav.index, columns=df_nav.columns
    ).dropna(subset=drop_cols)
    if result.empty:
        raise ValueError("total-return series is empty after alignment")
    return result, warnings


def ensure_risk_free_column(
    df_nav: pd.DataFrame,
    fund_names: Dict[str, str],
    *,
    weights_dict: Optional[Dict[str, float]] = None,
    holdings_dict: Optional[Dict[str, float]] = None,
) -> tuple[pd.DataFrame, Dict[str, str]]:
    needs_risk_free = False
    for source in (weights_dict or {}, holdings_dict or {}):
        if float(source.get("RiskFree", 0.0)) > 1e-12:
            needs_risk_free = True
            break

    if not needs_risk_free or "RiskFree" in df_nav.columns:
        return df_nav, fund_names

    df_with_risk_free = df_nav.copy()
    df_with_risk_free["RiskFree"] = 1.0
    updated_names = dict(fund_names)
    updated_names.setdefault("RiskFree", "无风险资产")
    return df_with_risk_free, updated_names
