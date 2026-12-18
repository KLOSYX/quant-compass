"""Explicit, retrospective ETF backfills and attribution of the shared research window."""

import numpy as np
import pandas as pd

from core.market_data import reconstruct_total_return_index
from core.offline_etf import (
    get_offline_etf_metadata,
    load_offline_etf_adjusted_series,
    search_offline_etfs,
    suggest_etf_proxies_for_fund,
)

SHORT_SAMPLE_CRITICAL_MONTHS = 24
SHORT_SAMPLE_WARNING_MONTHS = 36
SHORT_SAMPLE_CAUTION_MONTHS = 60
MIN_OVERLAP_MONTHS = 6
MIN_OVERLAP_CORRELATION = 0.90
MAX_OVERLAP_MONTHLY_TE = 0.025


def _iso(value):
    return None if pd.isna(value) else pd.Timestamp(value).date().isoformat()


def _validate_series(series):
    if (
        series.empty
        or not isinstance(series.index, pd.DatetimeIndex)
        or not series.index.is_monotonic_increasing
        or series.index.has_duplicates
        or series.index.hasnans
        or not np.isfinite(series).all()
        or (series <= 0).any()
    ):
        raise ValueError("Expected positive finite levels on unique increasing dates")


def evaluate_proxy_overlap(fund_daily_tr, proxy_daily_tr, end_date=None):
    """Compare consecutive monthly returns at common observation dates, without filling gaps."""
    _validate_series(fund_daily_tr)
    _validate_series(proxy_daily_tr)
    common = pd.DataFrame({"fund": fund_daily_tr, "proxy": proxy_daily_tr}).dropna()
    cutoff = common.index.max()
    if end_date is not None and pd.notna(cutoff):
        cutoff = min(pd.Timestamp(end_date), cutoff)
    levels = common.loc[:cutoff].resample("ME").last() if not common.empty else common
    returns = levels.loc[:cutoff].pct_change(fill_method=None).dropna()
    corr = None
    te = None
    if len(returns) >= 2:
        if returns.fund.nunique() > 1 and returns.proxy.nunique() > 1:
            corr = float(returns.fund.corr(returns.proxy))
        te = float((returns.fund - returns.proxy).std(ddof=1))
    return {
        "overlap_months": len(returns),
        "overlap_start": _iso(returns.index.min()),
        "overlap_end": _iso(returns.index.max()),
        "monthly_correlation": corr if pd.notna(corr) else None,
        "monthly_tracking_error": te,
        "passed": len(returns) >= MIN_OVERLAP_MONTHS
        and corr is not None
        and corr >= MIN_OVERLAP_CORRELATION
        and te is not None
        and te <= MAX_OVERLAP_MONTHLY_TE,
    }


def splice_proxy_before_inception(fund_daily_tr, proxy_daily_tr):
    """Anchor the last pre-inception level exactly to the first real level."""
    _validate_series(fund_daily_tr)
    _validate_series(proxy_daily_tr)
    prefix = proxy_daily_tr.loc[proxy_daily_tr.index < fund_daily_tr.index[0]]
    if prefix.empty:
        raise ValueError("Proxy has no observations before the first real fund NAV")
    prefix = (prefix / prefix.iloc[-1]) * fund_daily_tr.iloc[0]
    if pd.api.types.is_float_dtype(fund_daily_tr.dtype):
        prefix = prefix.astype(fund_daily_tr.dtype)
    _validate_series(prefix)
    return pd.concat([prefix, fund_daily_tr]).rename(fund_daily_tr.name)


def _etf_nav_total_return(proxy_code):
    # Reuse the same corporate-action reconciliation as the real fund leg.
    from core.data import _get_fund_nav

    nav = _get_fund_nav(proxy_code.split(".")[0], "ETF")
    if not nav.attrs.get("total_return_reconciled"):
        raise ValueError("ETF NAV total return could not be reconciled")
    return reconstruct_total_return_index(nav, nav.attrs["corporate_actions"])


def _fund_nav_overlap(fund, proxy, end_date):
    """Stricter heuristic for online peers. Reserve six months outside the ranking year."""
    cutoff = min(
        fund.index[-1],
        proxy.index[-1],
        pd.Timestamp(end_date) if end_date else fund.index[-1],
    )
    close = pd.offsets.MonthEnd().rollback(cutoff)
    levels = pd.DataFrame({"fund": fund, "proxy": proxy}).dropna().loc[:cutoff]
    monthly = levels.resample("ME").last().loc[:close]
    returns = monthly.pct_change(fill_method=None).tail(20)
    if len(returns) < 20 or returns.isna().any().any():
        return False
    # The oldest block is disjoint from the last 12 months even for a slightly stale ranking.
    for block in (returns.iloc[:6], returns.iloc[-6:], returns.iloc[-12:-6]):
        if block.fund.nunique() < 2 or block.proxy.nunique() < 2:
            return False
        error = block.proxy - block.fund
        volatility = block.fund.std()
        if not (
            block.fund.corr(block.proxy) >= 0.90
            and (error**2).mean() ** 0.5 <= 0.5 * volatility
            and error[block.fund.idxmin()] <= volatility
        ):
            return False
    return True


def resolve_history_proxy_series(fund_code, fund_daily_tr, spec, *, end_date=None):
    """Return the extended series and auditable channel attempts, or the original and rejection."""
    code = spec["proxy_code"].strip().upper()
    requested = spec.get("source", "auto")
    matches = [] if requested == "fund_nav" else search_offline_etfs(code)
    name = next(
        (
            item["name"]
            for item in matches
            if code in (item["etf_code"], item["base_code"])
        ),
        code,
    )
    report = dict(
        fund_code=fund_code,
        proxy_code=code,
        proxy_name=name,
        status="unavailable",
        requested_source=requested,
        selected_source=None,
        proxy_start_date=None,
        fund_real_start_date=_iso(fund_daily_tr.index[0]),
        overlap_months=0,
        overlap_start=None,
        overlap_end=None,
        monthly_correlation=None,
        monthly_tracking_error=None,
        reason=None,
        recommended_alternative_source=None,
        attempts=[],
    )
    sources = ("offline_etf_price", "etf_nav") if requested == "auto" else (requested,)
    for source in sources:
        attempt = dict(source=source, status="unavailable", reason=None)
        try:
            if source == "offline_etf_price":
                proxy = load_offline_etf_adjusted_series(code)
            elif source == "etf_nav":
                proxy = _etf_nav_total_return(code)
            elif source == "fund_nav":
                from core.data import _get_fund_list

                if code == fund_code or "." in code:
                    raise ValueError("Expected another open fund code")
                catalog = _get_fund_list()
                if (
                    catalog.at[code, "基金类型"] != catalog.at[fund_code, "基金类型"]
                    or "货币" in catalog.at[code, "基金类型"]
                ):
                    raise ValueError("Incompatible fund category")
                report["proxy_name"] = str(catalog.at[code, "基金简称"])
                proxy = _etf_nav_total_return(code)
            else:
                raise ValueError(f"Unknown proxy source {source}")
            attempt["proxy_start_date"] = _iso(proxy.index[0])
            metrics = evaluate_proxy_overlap(fund_daily_tr, proxy, end_date)
            passed = metrics.pop("passed")
            if source == "fund_nav" and passed:
                months = (
                    proxy.loc[: fund_daily_tr.index[0]].index.to_period("M").unique()
                )
                expected = pd.period_range(
                    proxy.index[0], fund_daily_tr.index[0], freq="M"
                )[:-1]
                passed = (
                    len(expected) > 0
                    and expected.isin(months).all()
                    and _fund_nav_overlap(fund_daily_tr, proxy, end_date)
                )
            attempt.update(metrics)
            if passed:
                extended = splice_proxy_before_inception(fund_daily_tr, proxy)
                attempt.update(status="applied", reason="overlap_quality_passed")
            else:
                attempt.update(
                    status="rejected_quality", reason="overlap_quality_failed"
                )
        except Exception as exc:
            attempt["reason"] = str(exc)
        report["attempts"].append(attempt)
        # If both channels fail, retain the measurable rejection as the headline.
        if report["status"] != "rejected_quality" or attempt["status"] != "unavailable":
            report.update(
                {key: value for key, value in attempt.items() if key != "source"}
            )
        if attempt["status"] == "applied":
            report["selected_source"] = source
            return extended, report
    if requested in ("offline_etf_price", "etf_nav"):
        report["recommended_alternative_source"] = (
            "etf_nav" if requested == "offline_etf_price" else "offline_etf_price"
        )
    return fund_daily_tr, report


def apply_history_proxies_to_loaded_data(
    daily_nav, daily_tr, history_proxies, end_date
):
    """Build research panels separately from the real quotes used for market snapshots."""
    prices = dict(daily_nav)
    returns = dict(daily_tr)
    splices = []
    for code, spec in (history_proxies or {}).items():
        if code not in daily_tr:
            raise ValueError(f"history_proxies contains unknown fund code: {code}")
        extended, report = resolve_history_proxy_series(
            code, daily_tr[code], spec, end_date=end_date
        )
        splices.append(report)
        if report["status"] == "applied":
            returns[code] = extended
            # Execution uses unit NAV, which can have a different scale from the TR index.
            prices[code] = splice_proxy_before_inception(daily_nav[code], extended)
    real_starts = {code: _iso(s.index[0]) for code, s in daily_tr.items()}
    effective_starts = {code: _iso(s.index[0]) for code, s in returns.items()}
    raw = dict(
        real_starts=real_starts,
        effective_starts=effective_starts,
        proxy_splices=splices,
    )
    price_frame = pd.DataFrame(prices).sort_index()
    monthly = (
        price_frame.resample("ME").last()
        if not price_frame.empty
        else price_frame.copy()
    )
    return monthly, price_frame, pd.DataFrame(returns).sort_index(), raw


def history_window_raw(raw, observed_tr, first_month_end):
    # Alignment can start on a weekend or on a day when only some funds quoted.
    # Use each fund's observed close in that month, never a later quote.
    month = observed_tr.loc[first_month_end.to_period("M").start_time : first_month_end]
    opening = {} if month.empty else month.ffill().iloc[-1].dropna().to_dict()
    return {**raw, "opening_total_returns": opening}


def align_research_opening_month(frame):
    opening = frame.attrs.get("history_window_raw", {}).get("opening_total_returns")
    monthly = frame.attrs.get("monthly_total_return")
    if opening and monthly is not None:
        seed = pd.DataFrame([opening], index=frame.index[:1])
        frame.attrs["monthly_total_return"] = monthly.combine_first(seed).reindex(
            columns=frame.columns
        )


def _month_diff(later, earlier):
    return later.to_period("M").ordinal - earlier.to_period("M").ordinal


def _sample_level(months):
    if months < SHORT_SAMPLE_CRITICAL_MONTHS:
        return "critical"
    if months < SHORT_SAMPLE_WARNING_MONTHS:
        return "warning"
    if months < SHORT_SAMPLE_CAUTION_MONTHS:
        return "caution"
    return "adequate"


def build_history_window_summary(
    fund_df,
    fund_names,
    start_date,
    end_date,
    active_codes,
    asset_categories=None,
    account_codes=None,
):
    """Explain lost month-end observations relative to the requested research universe."""
    first, last = fund_df.index.min(), fund_df.index.max()
    requested = pd.Timestamp(start_date) if start_date is not None else first
    first_requested_month = requested + pd.offsets.MonthEnd(0)
    raw = fund_df.attrs.get("history_window_raw", {})
    real = raw.get("real_starts", {})
    active_list = [
        code for code in active_codes if code != "RiskFree" and code in fund_df
    ]
    starts = {
        code: pd.Timestamp(
            raw.get("effective_starts", {}).get(code, fund_df[code].first_valid_index())
        )
        + pd.offsets.MonthEnd(0)
        for code in active_list
    }
    splices = raw.get("proxy_splices", [])
    lost = max(0, _month_diff(first, first_requested_month))
    months = len(fund_df)
    level = _sample_level(months)
    baseline_month = (
        first_requested_month
        if start_date is not None
        else min(starts.values(), default=first_requested_month)
    )
    limiting = []
    for code, effective in sorted(
        starts.items(), key=lambda item: (-item[1].to_period("M").ordinal, item[0])
    ):
        if effective <= baseline_month:
            continue
        inception = pd.Timestamp(real.get(code, effective))
        recover = max(
            [baseline_month] + [date for other, date in starts.items() if other != code]
        )
        name = fund_names.get(code, code)
        limiting.append(
            dict(
                code=code,
                name=name,
                earliest_daily_date=_iso(inception),
                earliest_month_end=_iso(inception + pd.offsets.MonthEnd(0)),
                own_months=max(0, _month_diff(last, inception) + 1),
                recovered_start_date_if_resolved=_iso(recover),
                recovered_months_if_resolved=max(0, _month_diff(first, recover)),
                active_proxy=next((s for s in splices if s["fund_code"] == code), None),
                suggested_proxies=suggest_etf_proxies_for_fund(
                    code, name, inception, (asset_categories or {}).get(code)
                ),
            )
        )
    account_set = set(active_list if account_codes is None else account_codes)
    fund_real_starts = {
        code: date for code, date in real.items() if code != "RiskFree" and date
    }
    return dict(
        requested_start_date=_iso(start_date),
        requested_end_date=_iso(end_date),
        actual_start_date=_iso(first),
        actual_end_date=_iso(last),
        common_months=months,
        truncated_months=lost,
        is_truncated=lost > 0,
        short_sample_level=level,
        needs_attention=lost > 0 or months < SHORT_SAMPLE_WARNING_MONTHS,
        limiting_funds=limiting,
        fund_real_starts=fund_real_starts,
        replay_start_date=_iso(first),
        replay_end_date=_iso(last),
        replay_months=months,
        replay_truncated=False,
        replay_limiting_funds=[],
        proxy_splices=splices,
        has_proxied_history=any(
            s["fund_code"] in account_set
            and s["status"] == "applied"
            and pd.Timestamp(s["fund_real_start_date"]) > first
            for s in splices
        ),
        offline_etf_catalog=get_offline_etf_metadata(),
    )


def apply_replay_window_to_summary(
    window,
    replay_frame,
    executable_substitutes,
    fund_names,
    account_codes=None,
):
    """Add actual account replay dates/months without overwriting the strategic window."""
    if replay_frame.empty:
        return window
    replay_first, replay_last = replay_frame.index.min(), replay_frame.index.max()
    replay_months = len(replay_frame)
    replay_truncated = replay_months < int(window["common_months"])
    if not replay_truncated:
        return window
    raw = replay_frame.attrs.get("history_window_raw", {})
    real = raw.get("real_starts", {})
    research_first = pd.Timestamp(window["actual_start_date"])
    replay_limiting = []
    for code in sorted(executable_substitutes):
        if code not in replay_frame:
            continue
        inception = pd.Timestamp(real.get(code, replay_frame[code].first_valid_index()))
        if inception + pd.offsets.MonthEnd(0) <= research_first:
            continue
        replay_limiting.append(
            dict(
                code=code,
                name=fund_names.get(code, code),
                earliest_daily_date=_iso(inception),
                earliest_month_end=_iso(inception + pd.offsets.MonthEnd(0)),
                own_months=max(0, _month_diff(replay_last, inception) + 1),
            )
        )
    account_set = set(
        [c for c in replay_frame.columns if c != "RiskFree"]
        if account_codes is None
        else account_codes
    )
    has_proxied = any(
        s["fund_code"] in account_set
        and s["status"] == "applied"
        and pd.Timestamp(s["fund_real_start_date"]) > replay_first
        for s in window.get("proxy_splices", [])
    )
    worst_months = min(int(window["common_months"]), replay_months)
    return {
        **window,
        "replay_start_date": _iso(replay_first),
        "replay_end_date": _iso(replay_last),
        "replay_months": replay_months,
        "replay_truncated": True,
        "replay_limiting_funds": replay_limiting,
        "short_sample_level": _sample_level(worst_months),
        "needs_attention": True,
        "has_proxied_history": has_proxied,
    }
