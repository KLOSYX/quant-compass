"""Read-only research. Search one limiting fund at a time to bound network use."""

import pandas as pd

from core import data
from core.history_proxy import _etf_nav_total_return, resolve_history_proxy_series
from core.offline_etf import suggest_etf_proxies_for_fund
from core.proxy_catalog import shortlist

ONLINE_BUDGET = 3


def search_proxies(code, start_date, end_date, effective_start):
    requested = pd.Period(start_date, "M")
    effective = pd.Period(effective_start, "M")
    end = pd.Timestamp(end_date)
    unavailable = set()
    result = dict(candidates=[], screened=0, checked=0, unavailable=[], rejected=[])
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

    def check(candidate):
        result["checked"] += 1
        extended, report = resolve_history_proxy_series(
            code, real, candidate, end_date=end
        )

        def reject(reason):
            result["rejected"].append(dict(code=candidate["proxy_code"], reason=reason))
            return False

        start = report.get("proxy_start_date")
        if start and pd.Period(start, "M") >= effective:
            return reject("late")
        if report["status"] == "unavailable":
            unavailable.add("nav")
            return reject("nav")
        if report["status"] != "applied":
            minimum = 20 if candidate["source"] == "fund_nav" else 6
            return reject("short" if report["overlap_months"] < minimum else "quality")
        first = max(requested, extended.index[0].to_period("M"))
        if first >= effective:
            return reject("late")
        required = pd.period_range(first, real.index[0], freq="M")
        if not required.isin(extended.index.to_period("M")).all():
            return reject("gap")
        result["candidates"].append(
            {
                **candidate,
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
    covered = False
    online = []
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
        seen = set()
        for candidate in online:
            symbol = candidate["proxy_code"].split(".")[0]
            if symbol in seen or symbol == code:
                continue
            seen.add(symbol)
            if check(candidate) or len(seen) >= ONLINE_BUDGET:
                break
    result["unavailable"] = sorted(unavailable)
    return result
