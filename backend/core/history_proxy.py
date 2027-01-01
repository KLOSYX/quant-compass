"""Retrospective history proxies, overlap validation, window attribution, and bounded peer search."""

from __future__ import annotations

from functools import lru_cache
import re
import time

import akshare as ak
import numpy as np
import pandas as pd

from core.nav_reconcile import reconstruct_total_return_index
from core.offline_etf import (
    SHORT_SAMPLE_CAUTION_MONTHS,
    SHORT_SAMPLE_CRITICAL_MONTHS,
    SHORT_SAMPLE_WARNING_MONTHS,
    _exposure,
    _iso,
    align_research_opening_month,
    apply_replay_window_to_summary,
    build_history_window_summary,
    get_offline_etf_metadata,
    history_window_raw,
    load_offline_etf_adjusted_series,
    search_offline_etfs,
    suggest_etf_proxies_for_fund,
)

__all__ = [
    "SHORT_SAMPLE_CAUTION_MONTHS",
    "SHORT_SAMPLE_CRITICAL_MONTHS",
    "SHORT_SAMPLE_WARNING_MONTHS",
    "align_research_opening_month",
    "apply_history_proxies_to_loaded_data",
    "apply_replay_window_to_summary",
    "build_history_window_summary",
    "evaluate_proxy_overlap",
    "get_offline_etf_metadata",
    "history_window_raw",
    "resolve_history_proxy_series",
    "search_proxies",
    "shortlist",
    "splice_proxy_before_inception",
]

MIN_OVERLAP_MONTHS = 6
MIN_OVERLAP_CORRELATION = 0.90
MAX_OVERLAP_MONTHLY_TE = 0.025
HORIZONS = ["近1月", "近3月", "近6月", "近1年"]
MAX_PROFILES = 5
ONLINE_BUDGET = 3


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
    _validate_series(fund_daily_tr)
    _validate_series(proxy_daily_tr)
    common = pd.DataFrame({"fund": fund_daily_tr, "proxy": proxy_daily_tr}).dropna()
    cutoff = common.index.max()
    if end_date is not None and pd.notna(cutoff):
        cutoff = min(pd.Timestamp(end_date), cutoff)
    levels = common.loc[:cutoff].resample("ME").last() if not common.empty else common
    returns = levels.loc[:cutoff].pct_change(fill_method=None).dropna()
    corr = te = None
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
    from core.data import _get_fund_nav

    nav = _get_fund_nav(proxy_code.split(".")[0], "ETF")
    if not nav.attrs.get("total_return_reconciled"):
        raise ValueError("ETF NAV total return could not be reconciled")
    return reconstruct_total_return_index(nav, nav.attrs["corporate_actions"])


def _fund_nav_overlap(fund, proxy, end_date):
    cutoff = min(
        fund.index[-1],
        proxy.index[-1],
        pd.Timestamp(end_date) if end_date else fund.index[-1],
    )
    close = pd.offsets.MonthEnd().rollback(cutoff)
    returns = (
        pd.DataFrame({"fund": fund, "proxy": proxy})
        .dropna()
        .loc[:cutoff]
        .resample("ME")
        .last()
        .loc[:close]
        .pct_change(fill_method=None)
        .tail(20)
    )
    if len(returns) < 20 or returns.isna().any().any():
        return False
    for blk in (returns.iloc[:6], returns.iloc[-6:], returns.iloc[-12:-6]):
        if blk.fund.nunique() < 2 or blk.proxy.nunique() < 2:
            return False
        err, vol = blk.proxy - blk.fund, blk.fund.std()
        if not (
            blk.fund.corr(blk.proxy) >= 0.90
            and (err**2).mean() ** 0.5 <= 0.5 * vol
            and err[blk.fund.idxmin()] <= vol
        ):
            return False
    return True


def resolve_history_proxy_series(fund_code, fund_daily_tr, spec, *, end_date=None):
    code, requested = spec["proxy_code"].strip().upper(), spec.get("source", "auto")
    matches = [] if requested == "fund_nav" else search_offline_etfs(code)
    name = next(
        (i["name"] for i in matches if code in (i["etf_code"], i["base_code"])), code
    )
    report = {
        **dict.fromkeys(
            (
                "selected_source",
                "proxy_start_date",
                "overlap_start",
                "overlap_end",
                "monthly_correlation",
                "monthly_tracking_error",
                "reason",
                "recommended_alternative_source",
            )
        ),
        "fund_code": fund_code,
        "proxy_code": code,
        "proxy_name": name,
        "status": "unavailable",
        "requested_source": requested,
        "fund_real_start_date": _iso(fund_daily_tr.index[0]),
        "overlap_months": 0,
        "attempts": [],
    }
    for source in (
        ("offline_etf_price", "etf_nav") if requested == "auto" else (requested,)
    ):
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
                expected = pd.period_range(
                    proxy.index[0], fund_daily_tr.index[0], freq="M"
                )[:-1]
                passed = (
                    len(expected) > 0
                    and expected.isin(
                        proxy.loc[: fund_daily_tr.index[0]]
                        .index.to_period("M")
                        .unique()
                    ).all()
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
        if report["status"] != "rejected_quality" or attempt["status"] != "unavailable":
            report.update({k: v for k, v in attempt.items() if k != "source"})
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
    prices, returns, splices = dict(daily_nav), dict(daily_tr), []
    for code, spec in (history_proxies or {}).items():
        if code not in daily_tr:
            raise ValueError(f"history_proxies contains unknown fund code: {code}")
        extended, report = resolve_history_proxy_series(
            code, daily_tr[code], spec, end_date=end_date
        )
        splices.append(report)
        if report["status"] == "applied":
            returns[code], prices[code] = (
                extended,
                splice_proxy_before_inception(daily_nav[code], extended),
            )
    raw = dict(
        real_starts={c: _iso(s.index[0]) for c, s in daily_tr.items()},
        effective_starts={c: _iso(s.index[0]) for c, s in returns.items()},
        proxy_splices=splices,
    )
    price_frame = pd.DataFrame(prices).sort_index()
    return (
        (
            price_frame.resample("ME").last()
            if not price_frame.empty
            else price_frame.copy()
        ),
        price_frame,
        pd.DataFrame(returns).sort_index(),
        raw,
    )


@lru_cache(maxsize=24)
def _summary(kind, category, day):
    frame = (
        ak.fund_open_fund_rank_em(symbol=category)
        if kind == "ranks"
        else ak.fund_scale_open_sina(symbol=category + "基金")
    )
    return frame.drop_duplicates("基金代码").set_index("基金代码")


@lru_cache(maxsize=512)
def _profile(code, week):
    frame = ak.fund_individual_basic_info_xq(symbol=code)
    info = dict(zip(frame["item"], frame["value"]))
    return re.sub(r"\s+", "", str(info.get("业绩比较基准") or "")).replace(
        "×", "*"
    ), pd.to_datetime(str(info.get("成立时间", "")), errors="coerce")


def _read_cached(loader, key, unavailable, default):
    try:
        return loader()
    except Exception:
        unavailable.add(key)
        return default


def _distances(frame, code, end):
    if (
        code not in frame.index
        or pd.isna(stamp := pd.Timestamp(frame.at[code, "日期"]))
        or not 0 <= (end - stamp).days <= 7
    ):
        return {}
    growth = (
        1
        + frame.loc[frame["日期"] == frame.at[code, "日期"], HORIZONS].apply(
            pd.to_numeric, errors="coerce"
        )
        / 100
    )
    intervals = growth.where(np.isfinite(growth) & (growth > 0))
    intervals = intervals / intervals.shift(1, axis=1, fill_value=1) - 1
    delta = (intervals - intervals.loc[code]).abs() / (
        intervals - intervals.median()
    ).abs().median().clip(lower=1e-6)
    return delta.loc[delta.count(axis=1) >= 3].mean(axis=1).dropna().to_dict()


def _family(name):
    return re.sub(r"[A-Z](类)?$", "", re.sub(r"[\s（）()]", "", name.upper()))


def _flags(name):
    return tuple(
        t in name.upper()
        for t in ("美元", "港币", "对冲", "增强", "可转债", "杠杆", "反向")
    )


def _bigram_jaccard(left, right):
    a, b = set(zip(left, left[1:])), set(zip(right, right[1:]))
    return len(a & b) / max(1, len(a | b))


def shortlist(code, effective, requested, end, unavailable):
    from core import data

    catalog = data._get_fund_list()
    name, kind = str(catalog.at[code, "基金简称"]), str(catalog.at[code, "基金类型"])
    group = next(
        (
            s
            for s in ("QDII", "债券型", "混合型", "股票型", "指数型")
            if s in kind or s in name
        ),
        None,
    )
    if not group or "货币" in kind:
        unavailable.add("category")
        return [], 0
    day = int(time.time() // 86400)
    ranks = _read_cached(
        lambda: _summary("ranks", group, day), "ranks", unavailable, pd.DataFrame()
    )
    dates = _read_cached(
        lambda: (
            _summary("dates", "股票型" if group == "指数型" else group, day)
            .get("成立日期", pd.Series(dtype=object))
            .to_dict()
        ),
        "dates",
        unavailable,
        {},
    )
    peers = catalog.loc[catalog["基金类型"] == kind, "基金简称"].dropna()
    distances = _read_cached(
        lambda: _distances(ranks.loc[ranks.index.isin(peers.index)], code, end),
        "ranks",
        unavailable,
        {},
    )
    _, exp = _exposure(name)
    families = {}
    for other, other_name in peers.items():
        if (
            other == code
            or not re.fullmatch(r"[0-9]{6}", other)
            or _flags(name) != _flags(other_name)
        ):
            continue
        start = pd.to_datetime(dates.get(other), errors="coerce")
        if pd.notna(start) and start.to_period("M") >= effective:
            continue
        fam = _family(other_name)
        same, (_, o_exp) = fam == _family(name), _exposure(other_name)
        sim = _bigram_jaccard(exp, o_exp)
        if not same and sim < 0.25 and not (group == "债券型" and other in distances):
            continue
        score = (
            not same,
            exp != o_exp,
            not (pd.notna(start) and start.to_period("M") <= requested),
            distances.get(other, float("inf")),
            -sim,
            other,
        )
        if fam not in families or score < families[fam][0]:
            families[fam] = (score, other, other_name, same)

    def get_prof(sym):
        return _read_cached(
            lambda: _profile(sym, day // 7), "profiles", unavailable, ("", pd.NaT)
        )

    initial = sorted(families.values())[:MAX_PROFILES]
    ref = get_prof(code)[0] if initial else ""
    choices = []
    for score, other, other_name, same in initial:
        comp, inc = get_prof(other)
        if pd.notna(inc) and inc.to_period("M") >= effective:
            continue
        matched = len(ref) >= 6 and comp == ref
        if (
            not same
            and not matched
            and (
                "指数" in kind
                or "ETF" in name.upper()
                or "QDII" in name.upper()
                or other not in distances
            )
        ):
            continue
        choices.append(
            (
                (not same, not matched, score),
                dict(
                    proxy_code=other,
                    proxy_name=other_name,
                    source="fund_nav",
                    reason="share" if same else ("benchmark" if matched else "peer"),
                    benchmark=comp or None,
                ),
            )
        )
    return [item for _, item in sorted(choices)], len(families)


def search_proxies(code, start_date, end_date, effective_start):
    from core import data

    requested, effective, end = (
        pd.Period(start_date, "M"),
        pd.Period(effective_start, "M"),
        pd.Timestamp(end_date),
    )
    unavailable: set[str] = set()
    result: dict = dict(
        candidates=[], screened=0, checked=0, unavailable=[], rejected=[]
    )
    if requested >= effective:
        return result
    try:
        catalog = data._get_fund_list()
        name = catalog.at[code, "基金简称"]
        if "货币" in catalog.at[code, "基金类型"]:
            return {**result, "unavailable": ["category"]}
        real = _etf_nav_total_return(code)
    except Exception:
        return {**result, "unavailable": ["target"]}

    def check(cand):
        result["checked"] += 1
        extended, report = resolve_history_proxy_series(code, real, cand, end_date=end)

        def reject(reason):
            result["rejected"].append(dict(code=cand["proxy_code"], reason=reason))
            return False

        if (start := report.get("proxy_start_date")) and pd.Period(
            start, "M"
        ) >= effective:
            return reject("late")
        if report["status"] == "unavailable":
            unavailable.add("nav")
            return reject("nav")
        if report["status"] != "applied":
            return reject(
                "short"
                if report["overlap_months"]
                < (20 if cand["source"] == "fund_nav" else 6)
                else "quality"
            )
        first = max(requested, extended.index[0].to_period("M"))
        if first >= effective:
            return reject("late")
        if (
            not pd.period_range(first, real.index[0], freq="M")
            .isin(extended.index.to_period("M"))
            .all()
        ):
            return reject("gap")
        result["candidates"].append(
            {
                **cand,
                "proxy_start_date": report["proxy_start_date"],
                "extension_months": effective.ordinal - first.ordinal,
                "overlap_months": report["overlap_months"],
                "correlation": report["monthly_correlation"],
                "tracking_error": report["monthly_tracking_error"],
            }
        )
        return first == requested

    try:
        offline = suggest_etf_proxies_for_fund(code, name, effective_start)
    except Exception:
        offline = []
        unavailable.add("offline")
    covered, online = False, []
    for etf in offline:
        if pd.Period(etf["first_price_date"], "M") >= effective:
            continue
        result["screened"] += 1
        item = dict(
            proxy_code=etf["etf_code"],
            proxy_name=etf["name"],
            reason="etf",
            source=etf["recommended_source"],
        )
        if item["source"] == "etf_nav":
            online.append(item)
        elif check(item):
            covered = True
            break

    if not covered:
        try:
            peers, count = shortlist(code, effective, requested, end, unavailable)
            result["screened"] += count
            online.extend(peers)
        except Exception:
            unavailable.add("catalog")
        seen: set[str] = set()
        for cand in online:
            sym = cand["proxy_code"].split(".")[0]
            if sym in seen or sym == code:
                continue
            seen.add(sym)
            if check(cand) or len(seen) >= ONLINE_BUDGET:
                break
    result["unavailable"] = sorted(unavailable)
    return result
