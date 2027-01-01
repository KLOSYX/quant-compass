"""Read and synchronize the purchased daily ETF archive for historical research."""

from contextlib import closing
from functools import lru_cache
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import zipfile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
ARCHIVES = ("2020-2025.zip", "2026.zip", "etf名称码表.zip")
PRICE_FIELDS = dict(
    zip(
        "股票代码 日期 开盘价 最高价 最低价 收盘价 成交量(股) 成交额(元) 涨停价 跌停价 前交易日收盘价 复权因子".split(),
        "code date open high low close volume amount upper_limit lower_limit previous_close vendor_factor".split(),
        strict=True,
    )
)
MAPPING_FIELDS = ["代码", "名称", "上市日期", "退市日期", "更新时间"]
OVERSEAS = re.compile(
    "QDII|海外|境外|亚太|日经|标普|纳指|纳斯达克|恒生|德国|法国|沙特|东南亚|印度|越南|OVERSEAS",
    re.I,
)
MANAGER = re.compile(
    r"^(南方|招商|易方达|博时|华夏|华泰柏瑞|嘉实|富国|汇添富|华安|广发|国泰|景顺长城|工银瑞信|天弘|鹏华|银华|中欧|建信|平安)(?:基金)?"
)
EMPTY = dict(
    available=False,
    first_price_date=None,
    latest_price_date=None,
    codes=0,
    mapping_codes=0,
)


def _location(explicit, env, relative):
    override = explicit if explicit is not None else os.environ.get(env)
    if override is not None:
        return Path(override).resolve()
    local, git = ROOT / relative, ROOT / ".git"
    if local.exists() or not git.is_file():
        return local
    admin = ROOT / git.read_text(encoding="utf-8").strip().removeprefix("gitdir: ")
    common = admin / "commondir"
    if common.is_file():
        shared = (admin / common.read_text().strip()).resolve().parent / relative
        if shared.exists():
            return shared
    return local


def _db(db_path):
    return _location(
        db_path, "QUANT_COMPASS_ETF_DB_PATH", "backend/data/purchased_etf.sqlite3"
    )


def _zips(zip_dir):
    return _location(zip_dir, "QUANT_COMPASS_ETF_ZIP_DIR", "data/eft_2020_2026")


def _reader(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def _stamp(path):
    s = path.stat()
    return s.st_mtime_ns, s.st_size, s.st_ctime_ns


@lru_cache(maxsize=16)
def _file_hash(path, stamp):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _sources(folder):
    return {p.name: _file_hash(p, _stamp(p)) for p in sorted(folder.glob("*.zip"))}


def _stats(db):
    first, last, count = db.execute(
        "select min(date), max(date), count(distinct code) from prices"
    ).fetchone()
    mappings = db.execute("select count(distinct 代码) from mapping").fetchone()[0]
    return dict(
        first_price_date=first,
        latest_price_date=last,
        codes=count,
        mapping_codes=mappings,
    )


@lru_cache(maxsize=8)
def _metadata(path, stamp):
    with _reader(path) as db:
        if not db.execute(
            "select 1 from sqlite_master where type='table' and name='metadata'"
        ).fetchone():
            return None, {}
        row = db.execute("select payload from metadata limit 1").fetchone()
        meta = json.loads(row[0]) if row else {}
        stats = {k: meta[k] for k in EMPTY if k != "available" and k in meta}
        if len(stats) != 4:
            stats = _stats(db)
        return stats, {s["file"]: s["sha256"] for s in meta.get("sources", [])}


def get_offline_etf_metadata(db_path=None, zip_dir=None):
    path, hashes = _db(db_path), _sources(_zips(zip_dir))
    if not path.is_file():
        return {**EMPTY, "zip_updates_detected": bool(hashes)}
    stats, prev = _metadata(path, _stamp(path))
    if stats is None:
        return {**EMPTY, "zip_updates_detected": bool(hashes)}
    return dict(
        available=True, **stats, zip_updates_detected=bool(hashes and hashes != prev)
    )


def sync_offline_etf_zips_to_sqlite(zip_dir=None, db_path=None):
    """Replace the three source tables together; failed imports roll back cleanly."""
    folder, path = _zips(zip_dir), _db(db_path)
    sources = _sources(folder)
    if missing := set(ARCHIVES) - sources.keys():
        raise ValueError(f"Missing ETF archives: {sorted(missing)}")
    with zipfile.ZipFile(folder / ARCHIVES[-1]) as zf:
        books = sorted(
            n
            for n in zf.namelist()
            if n.lower().endswith(".xlsx") and not Path(n).name.startswith("~$")
        )
        if not books:
            raise ValueError("Missing ETF mapping workbook")
        mapping = pd.read_excel(io.BytesIO(zf.read(books[-1])), dtype=str)[
            MAPPING_FIELDS
        ]
        if (
            mapping.empty
            or mapping["代码"].isna().any()
            or mapping["代码"].duplicated().any()
        ):
            raise ValueError("Empty ETF mapping or missing/duplicate mapping codes")
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("begin immediate")
        for tbl in ("prices", "mapping", "metadata"):
            db.execute(f"drop table if exists {tbl}")
        numeric = ", ".join(f"{f} real" for f in list(PRICE_FIELDS.values())[2:])
        db.execute(
            f"create table prices(code text not null, date text not null, {numeric})"
        )
        db.execute("create unique index prices_key on prices(code, date)")
        db.execute(
            "create table mapping(代码 text primary key, 名称 text, 上市日期 text, 退市日期 text, 更新时间 text)"
        )
        db.executemany(
            "insert into mapping values(?,?,?,?,?)",
            mapping.where(mapping.notna(), None).itertuples(index=False, name=None),
        )
        for archive_name in ARCHIVES[:2]:
            with zipfile.ZipFile(folder / archive_name) as zf:
                members = sorted(n for n in zf.namelist() if n.endswith(".csv.gz"))
                if not members:
                    raise ValueError(f"No ETF prices in {archive_name}")
                for name in members:
                    raw = zf.read(name)
                    digest = hashlib.sha256(raw).digest()
                    if digest in seen:
                        continue
                    seen.add(digest)
                    for chunk in pd.read_csv(
                        io.BytesIO(raw), compression="gzip", chunksize=50000
                    ):
                        frame = chunk.rename(columns=PRICE_FIELDS)[
                            list(PRICE_FIELDS.values())
                        ].copy()
                        frame["date"] = pd.to_datetime(
                            frame["date"].astype(str), errors="raise"
                        ).dt.strftime("%Y-%m-%d")
                        vals = frame.iloc[:, 2:].apply(pd.to_numeric, errors="raise")
                        frame[vals.columns] = vals
                        db.executemany(
                            "insert or replace into prices values(?,?,?,?,?,?,?,?,?,?,?,?)",
                            frame.itertuples(index=False, name=None),
                        )
        if sources != _sources(folder):
            raise ValueError("ETF archives changed during synchronization")
        stats = _stats(db)
        if not stats["codes"]:
            raise ValueError("Empty ETF price archives")
        payload = {
            **stats,
            "mapping_snapshot": books[-1],
            "sources": [{"file": k, "sha256": v} for k, v in sources.items()],
        }
        db.execute("create table metadata(payload text not null)")
        db.execute(
            "insert into metadata values(?)", (json.dumps(payload, ensure_ascii=False),)
        )
    _metadata.cache_clear()
    _catalog.cache_clear()
    return get_offline_etf_metadata(path, folder)


@lru_cache(maxsize=8)
def _catalog(path, stamp):
    with _reader(path) as db:
        rows = db.execute(
            """select m.代码, m.名称, m.上市日期, p.first, p.last, coalesce(p.days,0)
            from mapping m left join (
                select code, min(date) first, max(date) last, count(*) days from prices group by code
            ) p on m.代码=p.code order by m.代码"""
        )
        return tuple(
            dict(
                etf_code=code,
                base_code=code.split(".")[0],
                name=name,
                ipo_date=ipo,
                first_price_date=first,
                latest_price_date=last,
                price_days=days,
                is_qdii=bool(OVERSEAS.search(name or "")),
            )
            for code, name, ipo, first, last, days in rows
        )


def _items(db_path):
    path = _db(db_path)
    if path.is_file():
        stamp = _stamp(path)
        if _metadata(path, stamp)[0] is not None:
            return _catalog(path, stamp)
    return ()


def search_offline_etfs(query="", limit=20, db_path=None):
    q = query.strip().upper()
    return [
        i.copy()
        for i in _items(db_path)
        if q in i["etf_code"] or q in (i["name"] or "").upper()
    ][:limit]


def load_offline_etf_adjusted_series(etf_code, db_path=None):
    code = etf_code.strip().upper()
    if not re.fullmatch(r"\d{6}(?:\.(SH|SZ))?", code):
        raise ValueError(f"Invalid ETF code: {etf_code}")
    path = _db(db_path)
    if not path.is_file():
        raise ValueError(f"Offline ETF catalog unavailable for {code}")
    codes = [code] if "." in code else [code + ".SH", code + ".SZ"]
    with _reader(path) as db:
        rows = db.execute(
            f"select date, close, vendor_factor from prices where code in ({','.join('?' for _ in codes)}) order by date",
            codes,
        ).fetchall()
    if not rows:
        raise ValueError(f"No offline ETF prices for {code}")
    dates, closes, factors = zip(*rows)
    vals = np.array([closes, factors], dtype=float)
    series = pd.Series(vals.prod(axis=0), index=pd.to_datetime(dates), name=code)
    if (
        series.index.has_duplicates
        or series.index.hasnans
        or not np.isfinite(vals).all()
        or (vals <= 0).any()
        or not np.isfinite(series).all()
        or (series <= 0).any()
    ):
        raise ValueError(
            f"Invalid dates or non-positive/non-finite adjusted ETF prices for {code}"
        )
    return series


def _exposure(name):
    text = re.sub(r"[\s（）()\-]", "", name.upper())
    m = MANAGER.match(text)
    mgr = m[1] if m else ""
    text = re.sub(
        r"ETF|联接|发起式|QDII|指数基金|人民币|[AC]$", "", MANAGER.sub("", text)
    )
    return mgr, text


def suggest_etf_proxies_for_fund(
    fund_code,
    fund_name,
    fund_earliest_date,
    asset_category="other",
    db_path=None,
    max_candidates=3,
):
    mgr, idx = _exposure(fund_name or "")
    start = pd.Timestamp(fund_earliest_date)
    if len(idx) < 2 or pd.isna(start):
        return []
    ranked = []
    for item in _items(db_path):
        if not item["first_price_date"] or item["base_code"] == fund_code:
            continue
        o_mgr, o_idx = _exposure(item["name"] or "")
        if not o_idx.endswith(idx):
            continue
        days = (start - pd.Timestamp(item["first_price_date"])).days
        same_mgr = bool(mgr and mgr == o_mgr)
        score = (
            idx == o_idx and same_mgr,
            days >= 60,
            same_mgr,
            idx == o_idx,
            -abs(len(idx) - len(o_idx)),
        )
        ranked.append(
            (
                score,
                dict(
                    **item,
                    recommended_source="etf_nav"
                    if item["is_qdii"]
                    else "offline_etf_price",
                    estimated_extension_months=max(0, int(days / 30.4375)),
                ),
            )
        )
    ranked.sort(key=lambda e: e[0], reverse=True)
    return [c for _, c in ranked[:max_candidates]]


SHORT_SAMPLE_CRITICAL_MONTHS = 24
SHORT_SAMPLE_WARNING_MONTHS = 36
SHORT_SAMPLE_CAUTION_MONTHS = 60


def _iso(value):
    return None if pd.isna(value) else pd.Timestamp(value).date().isoformat()


def _month_diff(later, earlier):
    return later.to_period("M").ordinal - earlier.to_period("M").ordinal


def _sample_level(months):
    if months < SHORT_SAMPLE_CRITICAL_MONTHS:
        return "critical"
    if months < SHORT_SAMPLE_WARNING_MONTHS:
        return "warning"
    return "caution" if months < SHORT_SAMPLE_CAUTION_MONTHS else "adequate"


def history_window_raw(raw, observed_tr, first_month_end):
    month = observed_tr.loc[first_month_end.to_period("M").start_time : first_month_end]
    return {
        **raw,
        "opening_total_returns": {}
        if month.empty
        else month.ffill().iloc[-1].dropna().to_dict(),
    }


def align_research_opening_month(frame):
    opening = frame.attrs.get("history_window_raw", {}).get("opening_total_returns")
    monthly = frame.attrs.get("monthly_total_return")
    if opening and monthly is not None:
        seed = pd.DataFrame([opening], index=frame.index[:1])
        frame.attrs["monthly_total_return"] = monthly.combine_first(seed).reindex(
            columns=frame.columns
        )


def _has_proxied(splices, account_set, first_dt):
    return any(
        s["fund_code"] in account_set
        and s["status"] == "applied"
        and pd.Timestamp(s["fund_real_start_date"]) > first_dt
        for s in splices
    )


def _limiting_row(code, name, inc, last):
    return dict(
        code=code,
        name=name,
        earliest_daily_date=_iso(inc),
        earliest_month_end=_iso(inc + pd.offsets.MonthEnd(0)),
        own_months=max(0, _month_diff(last, inc) + 1),
    )


def build_history_window_summary(
    fund_df,
    fund_names,
    start_date,
    end_date,
    active_codes,
    asset_categories=None,
    account_codes=None,
):
    first, last = fund_df.index.min(), fund_df.index.max()
    first_req = (
        pd.Timestamp(start_date) if start_date is not None else first
    ) + pd.offsets.MonthEnd(0)
    raw = fund_df.attrs.get("history_window_raw", {})
    real, splices = raw.get("real_starts", {}), raw.get("proxy_splices", [])
    active_list = [c for c in active_codes if c != "RiskFree" and c in fund_df]
    starts = {
        c: pd.Timestamp(
            raw.get("effective_starts", {}).get(c, fund_df[c].first_valid_index())
        )
        + pd.offsets.MonthEnd(0)
        for c in active_list
    }
    lost, months = max(0, _month_diff(first, first_req)), len(fund_df)
    baseline = (
        first_req if start_date is not None else min(starts.values(), default=first_req)
    )
    limiting = []
    for code, eff in sorted(
        starts.items(), key=lambda x: (-x[1].to_period("M").ordinal, x[0])
    ):
        if eff <= baseline:
            continue
        inc, name = pd.Timestamp(real.get(code, eff)), fund_names.get(code, code)
        recover = max([baseline] + [d for other, d in starts.items() if other != code])
        limiting.append(
            {
                **_limiting_row(code, name, inc, last),
                "recovered_start_date_if_resolved": _iso(recover),
                "recovered_months_if_resolved": max(0, _month_diff(first, recover)),
                "active_proxy": next(
                    (s for s in splices if s["fund_code"] == code), None
                ),
                "suggested_proxies": suggest_etf_proxies_for_fund(
                    code, name, inc, (asset_categories or {}).get(code)
                ),
            }
        )
    account_set = set(active_list if account_codes is None else account_codes)
    return dict(
        requested_start_date=_iso(start_date),
        requested_end_date=_iso(end_date),
        actual_start_date=_iso(first),
        actual_end_date=_iso(last),
        common_months=months,
        truncated_months=lost,
        is_truncated=lost > 0,
        short_sample_level=_sample_level(months),
        needs_attention=lost > 0 or months < SHORT_SAMPLE_WARNING_MONTHS,
        limiting_funds=limiting,
        fund_real_starts={c: d for c, d in real.items() if c != "RiskFree" and d},
        replay_start_date=_iso(first),
        replay_end_date=_iso(last),
        replay_months=months,
        replay_truncated=False,
        replay_limiting_funds=[],
        proxy_splices=splices,
        has_proxied_history=_has_proxied(splices, account_set, first),
        offline_etf_catalog=get_offline_etf_metadata(),
    )


def apply_replay_window_to_summary(
    window, replay_frame, executable_substitutes, fund_names, account_codes=None
):
    if replay_frame.empty or len(replay_frame) >= int(window["common_months"]):
        return window
    r_first, r_last, r_months = (
        replay_frame.index.min(),
        replay_frame.index.max(),
        len(replay_frame),
    )
    real = replay_frame.attrs.get("history_window_raw", {}).get("real_starts", {})
    research_first = pd.Timestamp(window["actual_start_date"])
    replay_limiting = [
        _limiting_row(c, fund_names.get(c, c), inc, r_last)
        for c in sorted(executable_substitutes)
        if c in replay_frame
        and (inc := pd.Timestamp(real.get(c, replay_frame[c].first_valid_index())))
        + pd.offsets.MonthEnd(0)
        > research_first
    ]
    account_set = set(
        [c for c in replay_frame.columns if c != "RiskFree"]
        if account_codes is None
        else account_codes
    )
    return {
        **window,
        "replay_start_date": _iso(r_first),
        "replay_end_date": _iso(r_last),
        "replay_months": r_months,
        "replay_truncated": True,
        "replay_limiting_funds": replay_limiting,
        "short_sample_level": _sample_level(
            min(int(window["common_months"]), r_months)
        ),
        "needs_attention": True,
        "has_proxied_history": _has_proxied(
            window.get("proxy_splices", []), account_set, r_first
        ),
    }
