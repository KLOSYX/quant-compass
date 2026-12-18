"""Bounded retrospective screening over AKShare summaries, never a trading universe."""

from functools import lru_cache
import re
import time

import akshare as ak
import numpy as np
import pandas as pd

from core import data
from core.offline_etf import _exposure

HORIZONS = ["近1月", "近3月", "近6月", "近1年"]
MAX_PROFILES = 5


@lru_cache(maxsize=24)
def _summary(kind, category, day):
    if kind == "ranks":
        frame = ak.fund_open_fund_rank_em(symbol=category)
    else:
        frame = ak.fund_scale_open_sina(symbol=category + "基金")
    return frame.drop_duplicates("基金代码").set_index("基金代码")


@lru_cache(maxsize=512)
def _profile(code, week):
    frame = ak.fund_individual_basic_info_xq(symbol=code)
    data = dict(zip(frame["item"], frame["value"]))
    benchmark = re.sub(r"\s+", "", str(data.get("业绩比较基准") or "")).replace(
        "×", "*"
    )
    inception = pd.to_datetime(str(data.get("成立时间", "")), errors="coerce")
    return benchmark, inception


def _read(loader, key, unavailable, default):
    try:
        return loader()
    except Exception:
        unavailable.add(key)
        return default


def _distances(frame, code, end):
    # Snapshot horizons overlap. Compare separate blocks only, on the same NAV date.
    if code not in frame.index:
        return {}
    stamp = pd.Timestamp(frame.at[code, "日期"])
    if pd.isna(stamp) or not 0 <= (end - stamp).days <= 7:
        return {}
    rows = frame.loc[frame["日期"] == frame.at[code, "日期"], HORIZONS]
    growth = 1 + rows.apply(pd.to_numeric, errors="coerce") / 100
    growth = growth.where(np.isfinite(growth) & (growth > 0))
    intervals = growth / growth.shift(1, axis=1, fill_value=1) - 1
    scale = (intervals - intervals.median()).abs().median().clip(lower=1e-6)
    delta = (intervals - intervals.loc[code]).abs() / scale
    return delta.loc[delta.count(axis=1) >= 3].mean(axis=1).dropna().to_dict()


def _family(name):
    return re.sub(r"[A-Z](类)?$", "", re.sub(r"[\s（）()]", "", name.upper()))


def _flags(name):
    return tuple(
        token in name.upper()
        for token in ("美元", "港币", "对冲", "增强", "可转债", "杠杆", "反向")
    )


def _similarity(left, right):
    def grams(text):
        return set(zip(text, text[1:]))

    a, b = grams(left), grams(right)
    return len(a & b) / max(1, len(a | b))


def shortlist(code, effective, requested, end, unavailable):
    catalog = data._get_fund_list()
    target = catalog.loc[code]
    name = str(target["基金简称"])
    kind = str(target["基金类型"])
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
    ranks = _read(
        lambda: _summary("ranks", group, day), "ranks", unavailable, pd.DataFrame()
    )
    scale_group = "股票型" if group == "指数型" else group
    dates = _read(
        lambda: _summary("dates", scale_group, day)
        .get("成立日期", pd.Series(dtype=object))
        .to_dict(),
        "dates",
        unavailable,
        {},
    )
    peers = catalog.loc[catalog["基金类型"] == kind, "基金简称"].dropna()
    distances = _read(
        lambda: _distances(ranks.loc[ranks.index.isin(peers.index)], code, end),
        "ranks",
        unavailable,
        {},
    )
    _, exposure = _exposure(name)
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
        family = _family(other_name)
        same = family == _family(name)
        _, other_exposure = _exposure(other_name)
        similarity = _similarity(exposure, other_exposure)
        # Broad categories alone do not establish exposure, particularly for QDII.
        if (
            not same
            and similarity < 0.25
            and not (group == "债券型" and other in distances)
        ):
            continue
        covers = pd.notna(start) and start.to_period("M") <= requested
        score = (
            not same,
            exposure != other_exposure,
            not covers,
            distances.get(other, float("inf")),
            -similarity,
            other,
        )
        item = (score, other, other_name, same)
        if family not in families or score < families[family][0]:
            families[family] = item

    def profile(symbol):
        return _read(
            lambda: _profile(symbol, day // 7), "profiles", unavailable, ("", pd.NaT)
        )

    initial = sorted(families.values())[:MAX_PROFILES]
    reference = profile(code)[0] if initial else ""
    choices = []
    for score, other, other_name, same in initial:
        comparison, inception = profile(other)
        if pd.notna(inception) and inception.to_period("M") >= effective:
            continue
        matched = len(reference) >= 6 and comparison == reference
        if not same and not matched:
            # Do not infer a tracked index from the short name alone.
            if "指数" in kind or "ETF" in name.upper() or "QDII" in name.upper():
                continue
            if other not in distances:
                continue
        reason = "share" if same else "benchmark" if matched else "peer"
        choices.append(
            (
                (not same, not matched, score),
                dict(
                    proxy_code=other,
                    proxy_name=other_name,
                    source="fund_nav",
                    reason=reason,
                    benchmark=comparison or None,
                ),
            )
        )
    return [item for _, item in sorted(choices)], len(families)
