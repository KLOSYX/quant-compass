import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from core import data, history_proxy as history
from core.domain import ReturnQuality
from main import app


@pytest.fixture
def series():
    dates = pd.bdate_range("2020-01-01", "2026-12-02")
    returns = np.random.default_rng(7).normal(0.0002, 0.008, len(dates))
    proxy = pd.Series(np.cumprod(1 + returns), index=dates)
    real = (2.33 * proxy.loc["2024-05-21":]).rename("real_nav")
    return real, proxy


def test_splice_preserves_real_bytes_and_proxy_returns(series):
    real, proxy = series
    spliced = history.splice_proxy_before_inception(real, proxy)
    t0 = real.index[0]
    assert spliced.loc[t0:].to_numpy().tobytes() == real.to_numpy().tobytes()
    assert spliced.loc[:t0].iloc[-2] == spliced.loc[t0]
    prefix = proxy.loc[proxy.index < t0]
    np.testing.assert_allclose(
        spliced.loc[prefix.index].pct_change(), prefix.pct_change(), atol=1e-14
    )
    with pytest.raises(ValueError, match="before"):
        history.splice_proxy_before_inception(real, proxy.loc[t0:])


def test_overlap_requires_consecutive_returns_by_cutoff(series):
    real, proxy = series
    for cutoff, passed in [("2024-11-29", False), ("2024-11-30", True)]:
        result = history.evaluate_proxy_overlap(real, proxy, cutoff)
        assert result["passed"] == passed
        assert result["overlap_months"] == (6 if passed else 5)
    sparse = real[real.index.month != 8]
    assert (
        history.evaluate_proxy_overlap(sparse, proxy, "2024-11-30")["overlap_months"]
        == 4
    )
    assert not history.evaluate_proxy_overlap(real, proxy * 0 + 1)["passed"]
    assert not history.evaluate_proxy_overlap(real, proxy.iloc[:3])["passed"]
    assert not history.evaluate_proxy_overlap(real, proxy**5)["passed"]


def test_auto_fallback_keeps_both_quality_measurements(monkeypatch, series):
    real, proxy = series
    monkeypatch.setattr(
        history, "load_offline_etf_adjusted_series", lambda code: 1 / proxy
    )
    monkeypatch.setattr(history, "_etf_nav_total_return", lambda code: proxy)
    monkeypatch.setattr(history, "search_offline_etfs", lambda code: [])
    spec = {"proxy_code": "159687.SZ", "source": "offline_etf_price"}
    unchanged, rejected = history.resolve_history_proxy_series("021189", real, spec)
    assert unchanged is real and rejected["status"] == "rejected_quality"
    assert rejected["monthly_correlation"] < 0
    assert rejected["recommended_alternative_source"] == "etf_nav"
    extended, applied = history.resolve_history_proxy_series(
        "021189", real, {**spec, "source": "auto"}
    )
    assert len(extended) > len(real)
    assert [a["status"] for a in applied["attempts"]] == ["rejected_quality", "applied"]
    assert applied["selected_source"] == "etf_nav"
    assert applied["monthly_tracking_error"] < 1e-12


@pytest.fixture
def market(monkeypatch, tmp_path, series):
    real, proxy = series
    names = {"021189": "南方亚太精选ETF联接(QDII)A", "007339": "老主基金"}
    navs = {"021189": real.copy(), "007339": proxy**0.6}
    for s in navs.values():
        s.attrs["return_quality"] = ReturnQuality(
            status="verified", corporate_action_coverage_complete=True
        )
    monkeypatch.setattr(
        data, "_get_fund_list", lambda: pd.DataFrame({"基金简称": names})
    )
    monkeypatch.setattr(data, "_get_fund_nav", lambda code, kind: navs[code].copy())
    monkeypatch.setattr(history, "load_offline_etf_adjusted_series", lambda code: proxy)
    monkeypatch.setenv("QUANT_COMPASS_ETF_DB_PATH", str(tmp_path / "missing"))
    monkeypatch.setenv("QUANT_COMPASS_ETF_ZIP_DIR", str(tmp_path))
    return {
        "fund_codes": list(names),
        "fund_fees": {},
        "start_date": "2021-12-02",
        "end_date": "2026-12-02",
    }


def test_http_research_paths_share_window_and_proxy(market, monkeypatch):
    from api import routes

    # Inspect all replay inputs, including walk-forward, without running the optimizer.
    calls = []

    def replay(nav, *args, **kwargs):
        calls.append(nav.index[0])
        return {}

    monkeypatch.setattr(routes, "backtest_fixed_target", replay)
    monkeypatch.setattr(routes, "evaluate_executable_walk_forward", replay)
    with TestClient(app) as client:
        for use_proxy in (False, True):
            options = (
                {"history_proxies": {"021189": {"proxy_code": "159687.SZ"}}}
                if use_proxy
                else {}
            )
            payload = {**market, **options}
            a = client.post("/api/analyze", json=payload)
            b = client.post(
                "/api/backtest_strategies",
                json={
                    **payload,
                    "weights": {"021189": 1},
                    "monthly_investment": 100,
                    "include_walk_forward": True,
                },
            )
            assert a.status_code == b.status_code == 200, (a.text[:500], b.text[:500])
            window = a.json()["history_window"]
            assert window == b.json()["history_window"]
            assert window["has_proxied_history"] == use_proxy
            assert calls[-4:] == [pd.Timestamp(window["actual_start_date"])] * 4
            if use_proxy:
                assert window["short_sample_level"] == "adequate"
                assert window["proxy_splices"][0]["status"] == "applied"
            else:
                assert window["short_sample_level"] == "warning"
                (f,) = window["limiting_funds"]
                assert (f["code"], f["earliest_daily_date"]) == ("021189", "2024-05-21")
                assert f["recovered_start_date_if_resolved"] == "2021-12-31"
                assert (
                    f["recovered_months_if_resolved"]
                    == window["truncated_months"]
                    == 29
                )


def test_only_strategic_funds_limit_window_and_ties_are_not_recoverable(market):
    frame, names, _ = data.get_fund_data(
        market["fund_codes"],
        market["start_date"],
        market["end_date"],
        None,
        align_codes=["007339"],
    )
    report = history.build_history_window_summary(
        frame, names, market["start_date"], market["end_date"], ["007339"]
    )
    assert not report["limiting_funds"] and not report["is_truncated"]
    frame, names, _ = data.get_fund_data(
        market["fund_codes"], market["start_date"], market["end_date"], None
    )
    frame.attrs["history_window_raw"]["effective_starts"]["007339"] = "2024-05-15"
    report = history.build_history_window_summary(
        frame, names, market["start_date"], market["end_date"], market["fund_codes"]
    )
    assert [f["recovered_months_if_resolved"] for f in report["limiting_funds"]] == [
        0,
        0,
    ]
    # Staggered late-inception funds are ALL surfaced in one pass (newest first),
    # rather than forcing the user through one-by-one recalculation rounds.
    frame.attrs["history_window_raw"]["effective_starts"]["007339"] = "2023-06-15"
    staggered = history.build_history_window_summary(
        frame, names, market["start_date"], market["end_date"], market["fund_codes"]
    )
    assert [f["code"] for f in staggered["limiting_funds"]] == ["021189", "007339"]
    assert staggered["limiting_funds"][0]["recovered_months_if_resolved"] > 0


def test_check_history_prechecks_all_short_funds_without_frontier(market, monkeypatch):
    from api import routes as api_routes

    called_frontier = False

    def fail_if_called(*args, **kwargs):
        nonlocal called_frontier
        called_frontier = True
        raise AssertionError("check_history must not run frontier optimization")

    monkeypatch.setattr(api_routes, "calculate_efficient_frontier", fail_if_called)
    with TestClient(app) as client:
        response = client.post("/api/check_history", json=market)
        assert response.status_code == 200, response.text[:500]
        payload = response.json()
        assert not called_frontier
        assert [f["code"] for f in payload["history_window"]["limiting_funds"]] == [
            "021189"
        ]
        assert "021189" in payload["fund_names"]


def test_late_substitute_preserves_research_window_and_discloses_executable_dates(
    market,
):
    with TestClient(app) as client:
        response = client.post(
            "/api/backtest_strategies",
            json={
                **market,
                "weights": {"007339": 1},
                "monthly_investment": 100,
                "substitute_for": {"021189": "007339"},
                "include_walk_forward": True,
            },
        )
        assert response.status_code == 200, response.text[:700]
        result = response.json()
        assert result["history_window"]["actual_start_date"] == "2021-12-31"
        assert result["history_window"]["common_months"] > 36
        assert result["history_window"]["replay_truncated"] is True
        assert result["history_window"]["replay_start_date"] == "2024-05-31"
        assert result["history_window"]["replay_months"] < 36
        assert result["history_window"]["needs_attention"] is True
        assert [
            row["code"] for row in result["history_window"]["replay_limiting_funds"]
        ] == ["021189"]
        assert not result["history_window"]["limiting_funds"]
        assert min(result["fixed_target"]["history"]) == "2024-05"
        assert any("账户回放" in s and "2024-05-31" in s for s in result["warnings"])


def test_omitted_start_date_still_identifies_limiting_fund(market):
    with TestClient(app) as client:
        payload = {k: v for k, v in market.items() if k != "start_date"}
        response = client.post("/api/analyze", json=payload)
        assert response.status_code == 200
        window = response.json()["history_window"]
        assert window["needs_attention"] is True
        assert [f["code"] for f in window["limiting_funds"]] == ["021189"]


def test_exited_zero_exposure_proxy_does_not_taint_account_history(market):
    with TestClient(app) as client:
        for base_payload in [
            {
                **market,
                "risk_free_rate": 0.02,
                "weights": {"RiskFree": 1.0},
                "exit_fund_codes": ["021189", "007339"],
            },
            {
                **market,
                "risk_free_rate": 0.02,
                "weights": {"007339": 0.6, "RiskFree": 0.4},
                "initial_holdings": {"007339": 600.0},
                "exit_fund_codes": ["021189"],
            },
        ]:
            without_proxy = client.post(
                "/api/backtest_strategies",
                json={**base_payload, "monthly_investment": 100},
            )
            with_proxy = client.post(
                "/api/backtest_strategies",
                json={
                    **base_payload,
                    "monthly_investment": 100,
                    "history_proxies": {"021189": {"proxy_code": "159687.SZ"}},
                },
            )
            assert without_proxy.status_code == with_proxy.status_code == 200
            a, b = without_proxy.json(), with_proxy.json()
            assert a["history_window"]["has_proxied_history"] is False
            assert b["history_window"]["has_proxied_history"] is False
            assert b["history_window"]["proxy_splices"][0]["fund_code"] == "021189"
            assert not any("模拟历史" in w for w in b["warnings"])


def test_clipped_replay_after_fund_inception_clears_has_proxied_history(
    market, monkeypatch, series
):
    real, proxy = series
    late_sub = (proxy.loc["2024-06-15":] * 1.1).rename("990005")
    late_sub.attrs["return_quality"] = ReturnQuality(
        status="verified", corporate_action_coverage_complete=True
    )
    names = {
        "021189": "南方亚太精选ETF联接(QDII)A",
        "007339": "老主基金",
        "990005": "晚成立替代",
    }
    navs = {"021189": real.copy(), "007339": proxy**0.6, "990005": late_sub}
    for s in navs.values():
        s.attrs["return_quality"] = ReturnQuality(
            status="verified", corporate_action_coverage_complete=True
        )
    monkeypatch.setattr(
        data, "_get_fund_list", lambda: pd.DataFrame({"基金简称": names})
    )
    monkeypatch.setattr(data, "_get_fund_nav", lambda code, kind: navs[code].copy())
    with TestClient(app) as client:
        response = client.post(
            "/api/backtest_strategies",
            json={
                "fund_codes": list(names),
                "fund_fees": {},
                "start_date": "2021-12-02",
                "end_date": "2026-12-02",
                "substitute_for": {"990005": "007339"},
                "weights": {"007339": 0.6, "021189": 0.4},
                "initial_holdings": {"990005": 100.0},
                "monthly_investment": 100.0,
                "history_proxies": {"021189": {"proxy_code": "159687.SZ"}},
            },
        )
        assert response.status_code == 200, response.text[:500]
        body = response.json()
        hw = body["history_window"]
        assert hw["actual_start_date"] == "2021-12-31"
        assert hw["replay_start_date"] == "2024-06-30"
        assert hw["replay_truncated"] is True
        assert hw["has_proxied_history"] is False
        assert hw["proxy_splices"][0]["status"] == "applied"
        assert not any("模拟历史" in w for w in body["warnings"])


def test_proxy_universe_validation_and_live_order_isolation(market, monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from api import routes

    fixed_time = pd.Timestamp("2026-12-02T08:00:00Z")

    class FixedDatetime(data.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_time.tz_convert(tz).to_pydatetime()

    monkeypatch.setattr(data, "datetime", FixedDatetime)
    monkeypatch.setattr(
        pd.Timestamp, "now", staticmethod(lambda tz=None: fixed_time.tz_convert(tz))
    )

    store = Mock()
    store.save_decision.return_value = "fixture"
    monkeypatch.setattr(routes, "default_audit_store", lambda: nullcontext(store))

    def unexpected(*args, **kwargs):
        pytest.fail("unexpected proxy lookup")

    monkeypatch.setattr(history, "resolve_history_proxy_series", unexpected)
    specs = {"history_proxies": {"outside": {"proxy_code": "159687.SZ"}}}
    monthly = {
        "fund_codes": market["fund_codes"],
        "weights": {"021189": 1},
        "monthly_budget": 100,
    }
    with TestClient(app) as client:
        for endpoint, payload in [
            ("analyze", market),
            (
                "backtest_strategies",
                {**market, "weights": {"021189": 1}, "monthly_investment": 100},
            ),
        ]:
            response = client.post(f"/api/{endpoint}", json={**payload, **specs})
            assert (
                response.status_code == 400 and "outside" in response.json()["detail"]
            )
        baseline = client.post("/api/current_recommendation", json=monthly)
        proxied = client.post("/api/current_recommendation", json={**monthly, **specs})
        assert baseline.status_code == proxied.status_code == 200
        assert baseline.json() == proxied.json()
        stale_binding = client.post(
            "/api/current_recommendation",
            json={**monthly, "history_proxies": {"021189": {"source": "retired"}}},
        )
        assert stale_binding.status_code == 200
        assert stale_binding.json() == baseline.json()
