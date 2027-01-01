import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from core import data, history_proxy as history
from main import app

REQUEST = dict(
    code="000001",
    start_date="2021-12-18",
    end_date="2026-12-18",
    effective_start="2022-12-30",
)


@pytest.fixture
def market(monkeypatch):
    dates = pd.date_range("2020-01-31", "2026-11-30", freq="ME")
    changes = np.random.default_rng(20).normal(0.002, 0.002, len(dates))
    series = pd.Series((1 + changes).cumprod(), index=dates)
    real = series.loc["2024-05":] * 2
    symbols = ["00000" + str(i) for i in range(1, 9)]
    names = [
        "目标中短债A",
        "目标中短债C",
        "甲中短债A",
        "甲中短债C",
        "乙中短债",
        "丙中短债",
        "丁中短债",
        "戊中短债",
    ]
    frame = pd.DataFrame(
        {"基金简称": names, "基金类型": "债券型-中短债"}, index=symbols
    )
    monkeypatch.setattr(data, "FUND_LIST_CACHE", frame)
    monkeypatch.setattr(history, "suggest_etf_proxies_for_fund", lambda *a: [])
    monkeypatch.setattr(history, "search_offline_etfs", lambda *a: [])
    monkeypatch.setattr(
        history,
        "_etf_nav_total_return",
        lambda code: real if code == "000001" else series,
    )
    monkeypatch.setattr(
        history, "_profile", lambda code, week: ("中债综合财富指数", pd.NaT)
    )
    ranks = pd.DataFrame(
        {h: np.arange(len(names)) + i for i, h in enumerate(history.HORIZONS)},
        index=symbols,
    )
    ranks["日期"] = pd.Timestamp("2026-12-17")
    dates = pd.DataFrame(
        {"成立日期": ["2024-05-21", "2022-12-01"] + ["2020-01-01"] * 6}, index=symbols
    )
    monkeypatch.setattr(
        history, "_summary", lambda kind, *a: ranks if kind == "ranks" else dates
    )
    return real, series


def test_effective_start_and_confirmation_recheck(market, monkeypatch):
    real, series = market
    client = TestClient(app)
    response = client.post("/api/history_proxy_search", json=REQUEST)
    assert response.status_code == 200
    report = response.json()
    assert report["screened"] == 5  # skip self, same-month C, duplicate A/C
    assert report["checked"] == 1
    (candidate,) = report["candidates"]
    assert candidate["reason"] == "benchmark"
    assert candidate["extension_months"] == 12
    assert candidate["source"] == "fund_nav"
    extended, proof = history.resolve_history_proxy_series(
        "000001", real, candidate, end_date=REQUEST["end_date"]
    )
    assert proof["status"] == "applied"
    pd.testing.assert_series_equal(extended.loc[real.index], real)
    for invalid in (
        series.drop(pd.Timestamp("2022-08-31")),
        series**2,
        series.loc["2024-05":],
    ):
        monkeypatch.setattr(history, "_etf_nav_total_return", lambda code: invalid)
        unchanged, proof = history.resolve_history_proxy_series(
            "000001", real, candidate, end_date=REQUEST["end_date"]
        )
        assert proof["status"] == "rejected_quality"
        pd.testing.assert_series_equal(unchanged, real)
    for bad in ({"code": "RiskFree"}, {"effective_start": "2020-01-01"}, {"cash": 500}):
        assert (
            client.post(
                "/api/history_proxy_search", json={**REQUEST, **bad}
            ).status_code
            == 422
        )


def test_profile_catches_late_inception_before_downloading(market, monkeypatch):
    real, _ = market
    monkeypatch.setattr(
        history,
        "_profile",
        lambda *args: ("相同的业绩基准", pd.Timestamp("2022-12-01")),
    )
    monkeypatch.setattr(
        history,
        "_etf_nav_total_return",
        lambda code: real if code == "000001" else pytest.fail("too new"),
    )
    result = history.search_proxies(**REQUEST)
    assert result["screened"] > 0 and result["checked"] == 0


def test_search_budgets_and_partial_failure(market, monkeypatch):
    real, _ = market
    profiles, navs = [], []

    def missing(code, *args):
        profiles.append(code)
        raise ValueError()

    def unavailable(code):
        if code == "000001":
            return real
        navs.append(code)
        raise TimeoutError()

    monkeypatch.setattr(history, "_profile", missing)
    monkeypatch.setattr(history, "_etf_nav_total_return", unavailable)
    result = history.search_proxies(**REQUEST)
    assert len(profiles) == 6 and len(set(navs)) == 3
    assert result["unavailable"] == ["nav", "profiles"]
    assert not result["candidates"]


def test_offline_coverage_avoids_catalog_and_validates(market, monkeypatch):
    _, series = market
    monkeypatch.setattr(
        history,
        "suggest_etf_proxies_for_fund",
        lambda *a: [
            dict(
                etf_code="510001.SH",
                name="ETF",
                first_price_date="2020-01-31",
                recommended_source="offline_etf_price",
            )
        ],
    )
    monkeypatch.setattr(
        history, "load_offline_etf_adjusted_series", lambda code: series
    )
    monkeypatch.setattr(
        history, "shortlist", lambda *args: pytest.fail("unnecessary fetch")
    )
    result = history.search_proxies(**REQUEST)
    assert result["candidates"][0]["source"] == "offline_etf_price"


def test_non_overlapping_fingerprint_ignores_stale_and_future_data():
    frame = pd.DataFrame(
        [[1, 2, 4, 8], [1, 2, 4, 8], [0, 3, 4, 8], [1, 2, 4, 8]],
        columns=history.HORIZONS,
    )
    frame["日期"] = pd.to_datetime(["2026-12-16"] * 3 + ["2026-12-15"])
    distances = history._distances(frame, 0, pd.Timestamp("2026-12-18"))
    assert distances[1] == 0 < distances[2] and 3 not in distances
    assert not history._distances(frame, 0, pd.Timestamp("2025-12-18"))
    assert not history._distances(frame, 0, pd.Timestamp("2027-01-18"))
