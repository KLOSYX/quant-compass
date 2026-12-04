import gzip
import io
import zipfile

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from core import offline_etf as etf
from main import app


CASES = (
    (
        "021189",
        "南方亚太精选ETF联接(QDII)A",
        "159687.SZ",
        "南方基金南方东英富时亚太精选ETF(QDII)",
    ),
    ("012643", "招商中证红利ETF联接A", "515080.SH", "招商中证红利ETF"),
    ("007339", "易方达沪深300ETF联接C", "510310.SH", "易方达沪深300ETF"),
    ("002611", "博时黄金ETF联接C", "159937.SZ", "博时黄金ETF"),
)


@pytest.fixture
def archives(tmp_path, monkeypatch):
    db_path = tmp_path / "db.sqlite3"
    monkeypatch.setenv("QUANT_COMPASS_ETF_DB_PATH", str(db_path))
    monkeypatch.setenv("QUANT_COMPASS_ETF_ZIP_DIR", str(tmp_path))
    book = io.BytesIO()
    pd.DataFrame(
        [[code, name, "2019-01-01", None, "2026-01-01"] for _, _, code, name in CASES],
        columns=etf.MAPPING_FIELDS,
    ).to_excel(book, index=False, engine="openpyxl")
    with zipfile.ZipFile(tmp_path / etf.ARCHIVES[-1], "w") as out:
        out.writestr("mapping.xlsx", book.getvalue())
    for i, archive in enumerate(etf.ARCHIVES[:2]):
        prices = pd.DataFrame(
            [
                [code, f"202{i + 1}-02-03", 1, 2, 1, 1.5, 3, 4, 5, 0.1, 1, 2]
                for _, _, code, _ in CASES
            ],
            columns=list(etf.PRICE_FIELDS),
        )
        with zipfile.ZipFile(tmp_path / archive, "w") as out:
            out.writestr(
                "prices.csv.gz", gzip.compress(prices.to_csv(index=False).encode())
            )
    return tmp_path


def test_sync_adjusted_prices_search_and_suggestions(archives):
    assert etf.get_offline_etf_metadata()["available"] is False
    stats = etf.sync_offline_etf_zips_to_sqlite()
    assert stats == dict(
        available=True,
        codes=4,
        mapping_codes=4,
        first_price_date="2021-02-03",
        latest_price_date="2022-02-03",
        zip_updates_detected=False,
    )
    with TestClient(app) as client:
        for code, name, expected, _ in CASES:
            response = client.get(
                "/api/offline_etfs", params={"q": expected[:6], "limit": 1}
            )
            assert response.status_code == 200
            (item,) = response.json()["items"]
            assert (item["etf_code"], item["price_days"]) == (expected, 2)
            assert response.json()["catalog"] == stats
            assert etf.search_offline_etfs(item["name"])[0] == item
            best = etf.suggest_etf_proxies_for_fund(code, name, "2024-05-21")[0]
            assert best["etf_code"] == expected
            assert best["recommended_source"] == (
                "etf_nav" if code == "021189" else "offline_etf_price"
            )
            assert etf.load_offline_etf_adjusted_series(expected[:6]).tolist() == [3, 3]
        assert client.get("/api/offline_etfs?limit=101").status_code == 422
    assert etf.sync_offline_etf_zips_to_sqlite() == stats


def test_failed_source_update_preserves_committed_catalog(archives):
    stats = etf.sync_offline_etf_zips_to_sqlite()
    with zipfile.ZipFile(archives / etf.ARCHIVES[1], "w") as out:
        out.writestr("invalid.csv.gz", gzip.compress(b"wrong\n14\n"))
    assert etf.get_offline_etf_metadata()["zip_updates_detected"]
    with pytest.raises(KeyError):
        etf.sync_offline_etf_zips_to_sqlite()
    assert etf.get_offline_etf_metadata() == {**stats, "zip_updates_detected": True}
    assert etf.load_offline_etf_adjusted_series("159687.SZ").tolist() == [3, 3]
