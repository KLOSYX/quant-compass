"""Read and synchronize the purchased daily ETF archive for historical research."""

import hashlib
import io
import json
import os
import re
import sqlite3
import zipfile
from contextlib import closing
from functools import lru_cache
from pathlib import Path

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
    local = ROOT / relative
    git = ROOT / ".git"
    if local.exists() or not git.is_file():
        return local
    gitdir = git.read_text(encoding="utf-8").strip().removeprefix("gitdir: ")
    admin = ROOT / gitdir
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
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns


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
            # A rolled-back first import can leave a schema-less SQLite file.
            return None, {}
        row = db.execute("select payload from metadata limit 1").fetchone()
        meta = json.loads(row[0]) if row else {}
        stats = {k: meta[k] for k in EMPTY if k != "available" and k in meta}
        if len(stats) != 4:
            stats = _stats(db)
        return stats, {s["file"]: s["sha256"] for s in meta.get("sources", [])}


def get_offline_etf_metadata(db_path=None, zip_dir=None):
    path = _db(db_path)
    hashes = _sources(_zips(zip_dir))
    if not path.is_file():
        return {**EMPTY, "zip_updates_detected": bool(hashes)}
    stats, previous = _metadata(path, _stamp(path))
    if stats is None:
        return {**EMPTY, "zip_updates_detected": bool(hashes)}
    return dict(
        available=True,
        **stats,
        zip_updates_detected=bool(hashes and hashes != previous),
    )


def sync_offline_etf_zips_to_sqlite(zip_dir=None, db_path=None):
    """Replace the three source tables together. A failed import rolls back the catalog."""
    folder, path = _zips(zip_dir), _db(db_path)
    sources = _sources(folder)
    if missing := set(ARCHIVES) - sources.keys():
        raise ValueError(f"Missing ETF archives: {sorted(missing)}")
    with zipfile.ZipFile(folder / ARCHIVES[-1]) as archive:
        books = sorted(
            n
            for n in archive.namelist()
            if n.lower().endswith(".xlsx") and not Path(n).name.startswith("~$")
        )
        if not books:
            raise ValueError("Missing ETF mapping workbook")
        mapping = pd.read_excel(io.BytesIO(archive.read(books[-1])), dtype=str)[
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
        for table in ("prices", "mapping", "metadata"):
            db.execute(f"drop table if exists {table}")
        numeric = ", ".join(
            f"{field} real" for field in list(PRICE_FIELDS.values())[2:]
        )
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
            with zipfile.ZipFile(folder / archive_name) as archive:
                members = sorted(n for n in archive.namelist() if n.endswith(".csv.gz"))
                if not members:
                    raise ValueError(f"No ETF prices in {archive_name}")
                for name in members:
                    data = archive.read(name)
                    digest = hashlib.sha256(data).digest()
                    if digest in seen:
                        continue
                    seen.add(digest)
                    for chunk in pd.read_csv(
                        io.BytesIO(data), compression="gzip", chunksize=50000
                    ):
                        frame = chunk.rename(columns=PRICE_FIELDS)[
                            list(PRICE_FIELDS.values())
                        ].copy()
                        frame["date"] = pd.to_datetime(
                            frame["date"].astype(str), errors="raise"
                        ).dt.strftime("%Y-%m-%d")
                        values = frame.iloc[:, 2:].apply(pd.to_numeric, errors="raise")
                        frame[values.columns] = values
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
        item.copy()
        for item in _items(db_path)
        if q in item["etf_code"] or q in (item["name"] or "").upper()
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
            "select date, close, vendor_factor from prices where code in ("
            + ",".join("?" for _ in codes)
            + ") order by date",
            codes,
        ).fetchall()
    if not rows:
        raise ValueError(f"No offline ETF prices for {code}")
    dates, closes, factors = zip(*rows)
    values = np.array([closes, factors], dtype=float)
    series = pd.Series(values.prod(axis=0), index=pd.to_datetime(dates), name=code)
    if (
        series.index.has_duplicates
        or series.index.hasnans
        or not np.isfinite(values).all()
        or (values <= 0).any()
        or not np.isfinite(series).all()
        or (series <= 0).any()
    ):
        raise ValueError(
            f"Invalid dates or non-positive/non-finite adjusted ETF prices for {code}"
        )
    return series


def _exposure(name):
    text = re.sub(r"[\s（）()\-]", "", name.upper())
    match = MANAGER.match(text)
    manager = match[1] if match else ""
    text = MANAGER.sub("", text)
    text = re.sub(r"ETF|联接|发起式|QDII|指数基金|人民币|[AC]$", "", text)
    return manager, text


def suggest_etf_proxies_for_fund(
    fund_code,
    fund_name,
    fund_earliest_date,
    asset_category="other",
    db_path=None,
    max_candidates=3,
):
    manager, index = _exposure(fund_name or "")
    start = pd.Timestamp(fund_earliest_date)
    if len(index) < 2 or pd.isna(start):
        return []
    ranked = []
    for item in _items(db_path):
        if not item["first_price_date"] or item["base_code"] == fund_code:
            continue
        other_manager, other_index = _exposure(item["name"] or "")
        # Allow the full vendor/benchmark prefix in an ETF name (e.g. 富时亚太精选).
        # A sector suffix such as 沪深300医药 changes the exposure.
        if not other_index.endswith(index):
            continue
        days = (start - pd.Timestamp(item["first_price_date"])).days
        same_manager = bool(manager and manager == other_manager)
        score = (
            index == other_index and same_manager,
            days >= 60,
            same_manager,
            index == other_index,
            -abs(len(index) - len(other_index)),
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
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    return [candidate for _, candidate in ranked[:max_candidates]]
