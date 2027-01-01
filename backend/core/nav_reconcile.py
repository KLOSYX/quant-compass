"""Corporate-action parsing, cumulative-NAV reconciliation, and market-snapshot construction."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
import re
import time
from typing import Any

import numpy as np
import pandas as pd

from core.domain import (
    NO_OBSERVATIONS_AT_CUTOFF,
    AssetPriceSeries,
    AssetTotalReturnSeries,
    CorporateAction,
    MarketSnapshot,
    ReturnQuality,
)

DEFAULT_NAV_DECIMAL_PLACES = 4
EMPTY_ACTION_RETRY_DELAYS = (0.6, 1.2)


def dedup_dated_series(
    dates: pd.Series,
    values: pd.Series,
    *,
    conflict_prefix: str,
    empty_error: str | None = None,
    name: str | None = None,
    index_name: str | None = None,
) -> pd.Series:
    """Validate finite dated observations, fail on same-day value conflicts, sort and deduplicate."""
    dt = pd.to_datetime(dates, errors="coerce")
    vals = pd.to_numeric(values, errors="coerce")
    valid = dt.notna() & vals.notna()
    if not valid.any():
        if empty_error:
            raise ValueError(empty_error)
        return pd.Series(dtype=float, name=name)
    frame = pd.DataFrame(
        {"date": dt.loc[valid].values, "val": vals.loc[valid].to_numpy(dtype=float)}
    )
    conflicts = [
        pd.Timestamp(d).strftime("%Y-%m-%d")
        for d, grp in frame.groupby("date", sort=True)["val"]
        if len(grp) >= 2 and float(grp.max() - grp.min()) > 1e-12
    ]
    if conflicts:
        raise ValueError(f"{conflict_prefix}: " + ", ".join(conflicts[:5]))
    deduped = frame.sort_values("date", kind="mergesort").drop_duplicates(
        subset=["date"], keep="first"
    )
    return pd.Series(
        deduped["val"].to_numpy(dtype=float),
        index=pd.DatetimeIndex(deduped["date"], name=index_name),
        name=name,
        dtype=float,
    )


def _text_dp(raw: Any) -> int | None:
    if isinstance(raw, str) and "." in raw.strip():
        frac = raw.strip().partition(".")[2]
        if frac.isdigit() and frac:
            return min(6, len(frac))
    return None


def _float_dp(val: float) -> int:
    formatted = f"{float(val):.6f}".rstrip("0")
    return len(formatted.partition(".")[2]) if "." in formatted else 0


def infer_series_precisions(
    raw_series: pd.Series, dates: pd.Series, field_name: str
) -> tuple[pd.Series, str]:
    dt = pd.to_datetime(dates, errors="coerce")
    num = pd.to_numeric(raw_series, errors="coerce")
    mask = dt.notna() & num.notna()
    valid_dt, raw_v, num_v = dt.loc[mask], raw_series.loc[mask], num.loc[mask]
    if valid_dt.empty:
        p = 10.0 ** (-DEFAULT_NAV_DECIMAL_PLACES)
        return pd.Series(
            dtype=float
        ), f"{field_name}:assumed_default_{DEFAULT_NAV_DECIMAL_PLACES}dp:{p:g}"

    obs = [_float_dp(v) for r, v in zip(raw_v, num_v) if not isinstance(r, str)]
    max_obs = max(obs, default=0)
    float_dp = (
        min(6, max_obs)
        if max_obs > DEFAULT_NAV_DECIMAL_PLACES
        else DEFAULT_NAV_DECIMAL_PLACES
    )
    float_basis = (
        f"{field_name}:inferred_float_{'' if max_obs > DEFAULT_NAV_DECIMAL_PLACES else 'default_'}"
        f"{float_dp}dp:{10.0 ** (-float_dp):g}"
    )

    row_dps: list[int] = []
    text_n = 0
    for r in raw_v:
        dp = _text_dp(r)
        if dp is not None:
            row_dps.append(dp)
            text_n += 1
        else:
            row_dps.append(float_dp)

    precisions = (
        pd.Series([10.0 ** (-dp) for dp in row_dps], index=valid_dt, dtype=float)
        .groupby(level=0)
        .max()
        .sort_index()
    )
    lo, hi = min(row_dps), max(row_dps)
    if text_n == len(row_dps):
        basis = (
            f"{field_name}:observed_text_{lo}dp:{10.0 ** (-lo):g}"
            if lo == hi
            else f"{field_name}:observed_text_per_date_{lo}to{hi}dp"
        )
    elif text_n == 0:
        basis = float_basis
    else:
        basis = f"{field_name}:mixed_text_and_float_per_date_{lo}to{hi}dp"
    return precisions, basis


def distribution_per_share_with_precision(row) -> tuple[float, float, str]:
    for field, divisor in (
        ("每份分红", 1),
        ("每10份分红", 10),
        ("分红", 1),
        ("分红方案", 1),
    ):
        val = row.get(field)
        if val is None or pd.isna(val):
            continue
        amt = pd.to_numeric(val, errors="coerce")
        raw_txt = val.strip() if isinstance(val, str) else None
        if pd.isna(amt):
            m = re.fullmatch(
                r"\s*每\s*(\d+(?:\.\d+)?)?\s*份派现金\s*(\d+(?:\.\d+)?)\s*元\s*",
                str(val),
            )
            if not m or (m[1] is not None and float(m[1]) <= 0):
                raise ValueError(f"无法解析分红字段 {field}: {val}")
            divisor = 1.0 if m[1] is None else float(m[1])
            raw_txt, amt = m[2], float(m[2])
        per_share = float(amt) / divisor
        if not np.isfinite(per_share) or per_share < 0:
            raise ValueError(f"无效分红金额: {val}")
        dp = _text_dp(raw_txt)
        if dp is not None:
            prec = (10.0 ** (-dp)) / divisor
            return (
                per_share,
                prec,
                f"distribution:observed_text_{dp}dp_div{divisor:g}:{prec:g}",
            )
        dp = min(6, max(DEFAULT_NAV_DECIMAL_PLACES, _float_dp(float(amt))))
        prec = (10.0 ** (-dp)) / divisor
        return (
            per_share,
            prec,
            f"distribution:inferred_float_{dp}dp_div{divisor:g}:{prec:g}",
        )
    raise ValueError("缺少每份或每10份分红金额")


def parse_optional_action_date(
    row, *field_names: str
) -> tuple[pd.Timestamp | None, bool]:
    had_invalid = False
    for name in field_names:
        raw = row.get(name)
        if (
            raw is None
            or pd.isna(raw)
            or (isinstance(raw, str) and raw.strip() in {"", "--", "-"})
        ):
            continue
        parsed = pd.to_datetime(raw, errors="coerce")
        if pd.notna(parsed):
            return pd.Timestamp(parsed), False
        had_invalid = True
    return None, had_invalid


def _fetch_and_parse_actions(
    code: str, em_fetcher, fetch_with_retry, observed_at: datetime
):
    actions: list[CorporateAction] = []
    dist_precs: list[tuple[CorporateAction, float, str]] = []
    raw_resp: dict[str, list[dict[str, Any]]] = {}
    cov_ok = dates_ok = True
    warnings: list[str] = []

    for indicator, kind in (
        ("分红送配详情", "cash_distribution"),
        ("拆分详情", "split"),
    ):
        try:
            frame = fetch_with_retry(
                lambda ind=indicator: em_fetcher(symbol=code, indicator=ind),
                code,
                max_retries=2,
            )
            raw_resp[indicator] = frame.to_dict(orient="records")
        except Exception as exc:
            cov_ok = False
            warnings.append(f"{indicator} fetch: {type(exc).__name__}: {exc}")
            continue
        for idx, (_, row) in enumerate(frame.iterrows()):
            try:
                if kind == "cash_distribution":
                    ex_d, ex_bad = parse_optional_action_date(row, "除息日")
                    rec_d, rec_bad = parse_optional_action_date(row, "权益登记日")
                    pay_d, pay_bad = parse_optional_action_date(
                        row, "分红发放日", "红利发放日"
                    )
                    if ex_d is None:
                        cov_ok = False
                        warnings.append(
                            f"{indicator} row {idx}: {'invalid' if ex_bad else 'missing'} ex_date"
                        )
                        continue
                    for d, bad, lbl in (
                        (rec_d, rec_bad, "record_date"),
                        (pay_d, pay_bad, "payment_date"),
                    ):
                        if d is None:
                            dates_ok = False
                            warnings.append(
                                f"{indicator} row {idx}: {'invalid' if bad else 'missing'} {lbl}"
                            )
                    amt, d_prec, d_basis = distribution_per_share_with_precision(row)
                    act = CorporateAction(
                        asset_code=code,
                        kind="cash_distribution",
                        record_date=rec_d,
                        ex_date=ex_d,
                        payment_date=pay_d,
                        cash_per_share=float(amt),
                        source="akshare:eastmoney",
                        observed_at=observed_at,
                    )
                    actions.append(act)
                    dist_precs.append((act, d_prec, d_basis))
                else:
                    sp_d, sp_bad = parse_optional_action_date(
                        row, "拆分折算日", "除息日"
                    )
                    if sp_d is None:
                        cov_ok = False
                        warnings.append(
                            f"{indicator} row {idx}: {'invalid' if sp_bad else 'missing'} split_date"
                        )
                        continue
                    ratio = pd.to_numeric(
                        row.get("拆分比例", row.get("折算比例")), errors="coerce"
                    )
                    if pd.isna(ratio) or float(ratio) <= 0:
                        cov_ok = False
                        warnings.append(f"{indicator} row {idx}: invalid split_ratio")
                        continue
                    actions.append(
                        CorporateAction(
                            asset_code=code,
                            kind="split",
                            ex_date=sp_d,
                            split_ratio=float(ratio),
                            source="akshare:eastmoney",
                            observed_at=observed_at,
                        )
                    )
            except Exception as exc:
                cov_ok = False
                warnings.append(f"{indicator} row {idx}: {type(exc).__name__}: {exc}")
    return actions, dist_precs, raw_resp, cov_ok, dates_ok, warnings


def _compare_with_cumulative(nav, unit_p, cumulative, cum_p, actions, dist_precs):
    rebuilt = nav.copy()
    for a in actions:
        if a.kind == "cash_distribution" and a.ex_date is not None:
            rebuilt.loc[rebuilt.index >= a.ex_date] += a.cash_per_share
    aligned = pd.concat(
        [rebuilt.rename("rebuilt"), cumulative.rename("vendor")], axis=1, join="inner"
    ).dropna()
    if len(aligned) < 2 or not (aligned["vendor"] > 0).all():
        return None, None, False, []
    first_dt = aligned.index[0]
    aligned["rebuilt"] += aligned["vendor"].iloc[0] - aligned["rebuilt"].iloc[0]
    err = (aligned["rebuilt"] - aligned["vendor"]).abs()
    up, cp = unit_p.reindex(aligned.index), cum_p.reindex(aligned.index)
    bound = 0.5 * (float(up.iloc[0]) + up + float(cp.iloc[0]) + cp) + 1e-12
    bases: set[str] = set()
    for a, dp, db in dist_precs:
        if a.ex_date is not None and not pd.isna(a.ex_date) and a.ex_date > first_dt:
            bound.loc[bound.index >= a.ex_date] += 0.5 * dp
            bases.add(db)
    worst = (err / bound).idxmax()
    return (
        float(err.loc[worst]),
        float(bound.loc[worst]),
        bool((err <= bound).all()),
        sorted(bases),
    )


def reconcile_open_fund_actions(
    *,
    code: str,
    nav: pd.Series,
    unit_nav_precisions: pd.Series,
    unit_nav_precision_basis: str,
    em_fetcher,
    fetch_with_retry,
    retry_delays: tuple[float, ...] = EMPTY_ACTION_RETRY_DELAYS,
) -> pd.Series:
    actions, dist_precs, raw_resp, cov_ok, dates_ok, warns = _fetch_and_parse_actions(
        code, em_fetcher, fetch_with_retry, datetime.now(timezone.utc)
    )
    rec_err = rec_tol = None
    bases = [unit_nav_precision_basis]
    within = False
    try:
        cf = fetch_with_retry(
            lambda: em_fetcher(symbol=code, indicator="累计净值走势"),
            code,
            max_retries=2,
        )
        raw_resp["累计净值走势"] = cf.to_dict(orient="records")
        if {"净值日期", "累计净值"}.issubset(cf.columns):
            cum_p, cum_basis = infer_series_precisions(
                cf["累计净值"], cf["净值日期"], "cumulative_nav"
            )
            bases.append(cum_basis)
            try:
                cumulative = dedup_dated_series(
                    cf["净值日期"],
                    cf["累计净值"],
                    conflict_prefix="累计净值存在同日冲突记录",
                )
            except ValueError as exc:
                warns.append(str(exc))
                raise
            if any(a.kind == "split" for a in actions):
                cov_ok = False
            rec_err, rec_tol, within, d_bases = _compare_with_cumulative(
                nav, unit_nav_precisions, cumulative, cum_p, actions, dist_precs
            )
            for delay in retry_delays:
                if within or actions or rec_err is None or rec_tol is None:
                    break
                if delay > 0:
                    time.sleep(delay)
                r_act, r_dp, r_raw, r_cov, r_dt, r_w = _fetch_and_parse_actions(
                    code, em_fetcher, fetch_with_retry, datetime.now(timezone.utc)
                )
                if r_act:
                    actions, dist_precs, dates_ok, warns = r_act, r_dp, r_dt, r_w
                    raw_resp.update(r_raw)
                    cov_ok = r_cov and not any(a.kind == "split" for a in actions)
                    rec_err, rec_tol, within, d_bases = _compare_with_cumulative(
                        nav, unit_nav_precisions, cumulative, cum_p, actions, dist_precs
                    )
                    break
            bases.extend(d_bases)
        else:
            cov_ok = False
    except Exception:
        cov_ok = False

    tr_reconciled = bool(
        cov_ok
        and within
        and rec_err is not None
        and rec_tol is not None
        and rec_err <= rec_tol
    )
    full_cov = cov_ok and dates_ok
    nav.attrs.update(
        total_return_coverage_complete=cov_ok,
        total_return_reconciled=tr_reconciled,
        corporate_actions=tuple(actions),
        corporate_action_source_responses=raw_resp,
        return_quality=ReturnQuality(
            status="reconciled" if full_cov and tr_reconciled else "partial",
            corporate_action_coverage_complete=full_cov,
            reconciliation_error=rec_err,
            reconciliation_tolerance=rec_tol,
            availability_quality="observed",
            warnings=tuple(warns),
            reconciliation_error_unit="per_share_nav_absolute",
            reconciliation_precision_basis=tuple(bases),
        ),
    )
    return nav


# --- Corporate-action total-return reconstruction & snapshot builder ---
def cutoff_histories(daily_quotes, quality, start, end):
    prices, cutoff_q = {}, dict(quality)
    for code, quotes in daily_quotes.items():
        hist = quotes.loc[:end].dropna()
        obs = hist.loc[start:]
        prices[code] = obs if not obs.empty else hist
        if hist.empty:
            cutoff_q[code] = ReturnQuality(
                status="unsupported",
                corporate_action_coverage_complete=False,
                warnings=(NO_OBSERVATIONS_AT_CUTOFF,),
            )
    return prices, cutoff_q


def reconstruct_total_return_index(
    price_series: pd.Series, corporate_actions: Iterable[CorporateAction] = ()
) -> pd.Series:
    prices = price_series.astype(float).replace([np.inf, -np.inf], np.nan).dropna()
    prices.index = pd.to_datetime(prices.index)
    prices = prices.sort_index()
    if prices.empty or (prices <= 0).any():
        raise ValueError("price series must contain positive finite observations")
    dists: dict[pd.Timestamp, float] = {}
    splits: dict[pd.Timestamp, float] = {}
    for a in corporate_actions:
        if a.ex_date is None or a.ex_date > prices.index[-1]:
            continue
        dt = prices.index[prices.index.searchsorted(a.ex_date)]
        if a.kind == "cash_distribution":
            dists[dt] = dists.get(dt, 0.0) + a.cash_per_share
        elif a.kind == "split":
            splits[dt] = splits.get(dt, 1.0) * a.split_ratio
    levels = [1.0]
    for i in range(1, len(prices)):
        ts = prices.index[i]
        ret = (
            float(prices.iloc[i]) * splits.get(ts, 1.0) + dists.get(ts, 0.0)
        ) / float(prices.iloc[i - 1]) - 1.0
        if not np.isfinite(ret) or ret <= -1.0:
            raise ValueError(
                "corporate-action reconstruction produced an invalid return"
            )
        levels.append(levels[-1] * (1.0 + ret))
    return pd.Series(levels, index=prices.index, dtype=float, name="total_return_index")


def build_market_snapshot(
    *,
    price_series: Mapping[str, pd.Series],
    corporate_actions: Iterable[CorporateAction],
    return_quality: Mapping[str, ReturnQuality],
    source: str,
    fetched_at,
    available_at: Mapping[str, object] | None = None,
    observed_nav_dates: bool = False,
) -> MarketSnapshot:
    actions = tuple(corporate_actions)
    fetched = pd.Timestamp(fetched_at)
    prices = {
        c: AssetPriceSeries(
            c, s, source, fetched, return_quality[c].availability_quality
        )
        for c, s in price_series.items()
    }
    total_returns = {
        c: AssetTotalReturnSeries(
            c,
            s.rename("total_return_index")
            if s.empty and NO_OBSERVATIONS_AT_CUTOFF in return_quality[c].warnings
            else reconstruct_total_return_index(
                s, [a for a in actions if a.asset_code == c]
            ),
            source,
        )
        for c, s in price_series.items()
    }
    avail = {
        c: pd.Timestamp((available_at or {}).get(c, fetched)) for c in price_series
    }
    return MarketSnapshot(
        price_series=prices,
        total_return_series=total_returns,
        corporate_actions=actions,
        return_quality=return_quality,
        fetched_at=fetched,
        available_at=avail,
        source=f"{source}:observed-nav-v1" if observed_nav_dates else source,
    )


def ensure_snapshot_columns(
    snapshot: MarketSnapshot | None,
    fund_df: pd.DataFrame,
    data_quality: Mapping[str, ReturnQuality],
    as_of: pd.Timestamp,
    *,
    data_unavailable: bool,
    risk_free_return_missing: bool,
) -> MarketSnapshot:
    """Build or patch a MarketSnapshot with missing auxiliary columns without altering existing freshness."""

    def _quality_for(code: str) -> ReturnQuality:
        if data_unavailable or (code == "RiskFree" and risk_free_return_missing):
            return ReturnQuality(
                status="partial",
                corporate_action_coverage_complete=False,
                availability_quality="inferred",
            )
        return data_quality.get(
            code,
            ReturnQuality(
                status="verified",
                corporate_action_coverage_complete=True,
                availability_quality="inferred",
            ),
        )

    if snapshot is None:
        return build_market_snapshot(
            price_series=fund_df,
            corporate_actions=(),
            return_quality={c: _quality_for(c) for c in fund_df.columns},
            source="caller-supplied",
            fetched_at=as_of,
            available_at={c: as_of for c in fund_df.columns},
        )
    missing = [c for c in fund_df.columns if c not in snapshot.price_series]
    if not missing:
        return snapshot
    prices, rets, qual, avail = (
        dict(snapshot.price_series),
        dict(snapshot.total_return_series),
        dict(snapshot.return_quality),
        dict(snapshot.available_at),
    )
    for c in missing:
        s = fund_df[c].astype(float)
        src = (
            "missing-risk-free-placeholder"
            if c == "RiskFree" and risk_free_return_missing
            else "caller-supplied"
        )
        prices[c] = AssetPriceSeries(c, s, src, as_of, "inferred")
        rets[c] = AssetTotalReturnSeries(c, s, src)
        qual[c] = _quality_for(c)
        avail[c] = as_of
    return MarketSnapshot(
        prices,
        rets,
        snapshot.corporate_actions,
        qual,
        snapshot.fetched_at,
        avail,
        snapshot.source,
    )
