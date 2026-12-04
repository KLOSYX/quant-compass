"""Independent risk-budget, attribution and target-universe oracles."""

from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings, strategies as st

from api import routes
from core.domain import ReturnQuality
from core.target_candidates import (
    build_erc_reference_candidates,
    build_hierarchical_correlation_candidate,
    calculate_candidate_risk_audit,
    detect_duplicate_exposures,
    solve_correlation_erc,
)
from main import app


@pytest.fixture
def market():
    rng = np.random.default_rng(131)
    categories = {
        "E": "equity",
        "F": "equity",
        "G": "gold",
        "B": "bond",
        "M": "money_market",
        "N": "cash_equivalent",
    }
    changes = rng.normal(0.002, 1, (37, 6)) * [0.06, 0.07, 0.04, 0.01, 0.0001, 0.0005]
    nav = pd.DataFrame(
        (1 + changes).cumprod(axis=0),
        columns=list(categories),
        index=pd.date_range("2021-01-31", periods=37, freq="ME"),
    )
    return nav, categories


@settings(max_examples=25, deadline=None)
@given(seed=st.integers(0, 99999), n=st.integers(1, 12))
def test_spinu_stationarity_independent_of_solver(seed, n):
    sample = pd.DataFrame(np.random.default_rng(seed).normal(size=(20, n)))
    corr = sample.corr()
    result = solve_correlation_erc(corr)
    matrix = 0.8 * corr.to_numpy() + 0.2 * np.eye(n)
    w = np.array(list(result["weights"].values()))
    x = w / np.sqrt(w @ matrix @ w)
    assert result["optimality_verified"] and result["max_kkt_residual"] <= 1e-8
    assert np.linalg.norm(matrix @ x - 1 / (n * x), ord=np.inf) <= 1e-8
    assert np.all(w > 0) and w.sum() == pytest.approx(1)


def test_metric_is_correlation_and_zero_variance_rows_are_orthogonal():
    raw = pd.DataFrame({"A": [2, 4, 6], "B": [8, 16, 24], "C": [3, 3, 3]})
    weights = solve_correlation_erc(raw.corr())["weights"]
    assert weights["A"] == pytest.approx(weights["B"])
    assert weights["C"] / weights["A"] == pytest.approx(np.sqrt(1.8))


def test_linked_copy_does_not_change_bucket_returns_weights_or_training_dates(market):
    nav, categories = market
    nav2 = nav.assign(clone=nav["E"])
    cats = {**categories, "clone": "equity"}
    warnings = detect_duplicate_exposures(
        nav2.pct_change(), {}, {"E": "Shares A", "clone": "Shares C"}
    )
    assert warnings == [
        {
            "code_a": "E",
            "code_b": "clone",
            "name_a": "Shares A",
            "name_b": "Shares C",
            "correlation": pytest.approx(1),
            "suggested_action": "link_as_substitute",
        }
    ]
    linked = {"clone": "E"}
    assert detect_duplicate_exposures(nav2.pct_change(), linked, {}) == []
    nav2.loc[nav2.index[:17], "clone"] = np.nan
    original = build_hierarchical_correlation_candidate(nav, categories)
    copied = build_hierarchical_correlation_candidate(nav2, cats, linked)
    assert copied["weights"] == {**original["weights"], "clone": 0.0}
    assert copied["optimality_verified"] and copied["max_kkt_residual"] <= 1e-8
    assert (
        copied["macro_bucket_map"]["M"]
        == copied["macro_bucket_map"]["N"]
        == "liquidity"
    )
    assert (
        copied["risk_audit"]["worst_historical_months"]
        == original["risk_audit"]["worst_historical_months"]
    )
    returns = nav.pct_change().dropna()
    buckets = pd.DataFrame(
        {
            category: returns[members]
            @ (
                pd.Series(original["weights"])[members]
                / sum(original["weights"][c] for c in members)
            )
            for category, members in {
                "equity": ["E", "F"],
                "gold": ["G"],
                "bond": ["B"],
                "liquidity": ["M", "N"],
            }.items()
        }
    )
    bucket_weights = np.array(
        [
            sum(
                original["weights"][code]
                for code in nav
                if original["macro_bucket_map"][code] == bucket
            )
            for bucket in buckets
        ]
    )
    corr = 0.8 * buckets.corr().to_numpy() + 0.2 * np.eye(4)
    rc = bucket_weights * (corr @ bucket_weights)
    assert rc / rc.sum() == pytest.approx([0.25] * 4)
    assert (
        "other_category_present"
        in build_hierarchical_correlation_candidate(nav, {**categories, "B": "other"})[
            "warnings"
        ]
    )


def test_erc_references_equalize_shrunk_covariance_contributions(market):
    nav, cats = market
    results = build_erc_reference_candidates(nav, cats)
    for method, result in results.items():
        codes = list(nav) if method == "erc_full_universe" else ["E", "F", "G", "B"]
        cov = nav[codes].pct_change().dropna().cov().to_numpy()
        shrunk = 0.8 * cov + 0.2 * np.diag(np.diag(cov))
        w = np.array([result["weights"][code] for code in codes])
        assert result["optimality_verified"] and w.sum() == pytest.approx(1)
        rc = w * (shrunk @ w)
        assert rc / rc.sum() == pytest.approx([1 / len(codes)] * len(codes))
        assert all(result["weights"][c] == 0 for c in set(nav) - set(codes))
    assert results["erc_full_universe"]["weights"]["M"] > 0.5


def test_unavailable_reference_distinguishes_zero_risk_and_empty_comparison(market):
    nav, cats = market
    references = build_erc_reference_candidates(nav.assign(RiskFree=1.0), cats)
    full = references["erc_full_universe"]
    assert not full["optimality_verified"] and full["weights"] == {}
    assert full["warnings"] == ["zero_variance_erc_undefined"]
    assert references["erc_risky_only"]["optimality_verified"]
    only_safe = build_erc_reference_candidates(nav[["M"]], {"M": "money_market"})
    assert only_safe["erc_risky_only"]["warnings"] == ["empty_risky_universe"]


def test_variance_and_stress_match_independent_market_arithmetic(market):
    nav, cats = market
    weights = {"E": 0.8, "F": 0.05, "G": 0.09, "B": 0.06}
    audit = calculate_candidate_risk_audit(weights, nav, cats, {"E": "Equity"})
    obs = nav[list(weights)].pct_change().dropna()
    w = np.array(list(weights.values()))
    empirical = np.cov(obs, rowvar=False)
    cov = 0.8 * empirical + 0.2 * np.diag(empirical.diagonal())
    variance = w @ cov @ w
    expected = w * (cov @ w) / variance
    assert audit["status"] == "ok"
    assert audit["portfolio_annualized_volatility"] == pytest.approx(
        np.sqrt(12 * variance)
    )
    assets = audit["asset_contributions"]
    assert [row["variance_contribution"] for row in assets] == pytest.approx(expected)
    assert assets[0]["name"] == "Equity" and assets[0]["high_concentration"]
    assert sum(
        row["variance_contribution"] for row in audit["category_contributions"]
    ) == pytest.approx(1)
    assert {"asset:E", "category:equity"} <= set(audit["concentration_warnings"])
    worst = (obs @ w).nsmallest(3)
    for row, (month, total) in zip(
        audit["worst_historical_months"], worst.items(), strict=True
    ):
        assert row["month"] == month.strftime("%Y-%m")
        assert row["portfolio_return"] == pytest.approx(total)
        assert row["category_impacts"]["equity"] == pytest.approx(
            obs.at[month, "E"] * 0.8 + obs.at[month, "F"] * 0.05
        )
        assert sum(row["category_impacts"].values()) == pytest.approx(total)
    for row, (scenario_id, shocked) in zip(
        audit["deterministic_stress_scenarios"],
        [
            ("equity_down_15", ("equity",)),
            ("gold_down_15", ("gold",)),
            ("equity_gold_down_15", ("equity", "gold")),
            ("growth_down_15", ("equity", "gold", "commodity", "other")),
        ],
        strict=True,
    ):
        impact = -0.15 * sum(v for c, v in weights.items() if cats[c] in shocked)
        assert row["id"] == scenario_id
        assert row["shocks"] == dict.fromkeys(shocked, -0.15)
        assert row["portfolio_return_impact"] == pytest.approx(impact)
        assert row["loss_per_100k"] == pytest.approx(-100000 * impact)


@pytest.mark.parametrize("observations", [1, 2, 5])
def test_zero_or_unknown_risk_shares_are_null_but_shocks_are_computable(observations):
    nav = pd.DataFrame(
        {"E": np.ones(observations)},
        index=pd.date_range("2024-01-31", periods=observations, freq="ME"),
    )
    audit = calculate_candidate_risk_audit({"E": 1}, nav, {"E": "equity"}, {})
    assert audit["status"] == "unavailable"
    assert audit["asset_contributions"][0]["variance_contribution"] is None
    assert audit["category_contributions"][0]["variance_contribution"] is None
    assert audit["deterministic_stress_scenarios"][0]["loss_per_100k"] == 15000


def test_analyze_contract_normal_linked_and_fallback(monkeypatch, market):
    nav, cats = market
    nav = nav.assign(copy=nav["E"])
    cats = {**cats, "copy": "equity"}
    requests = []

    def supply_nav(*args, **kwargs):
        requests.append(kwargs.get("align_codes"))
        return nav.copy(), {}, []

    monkeypatch.setattr(routes, "get_fund_data", supply_nav)
    request = {
        "fund_codes": list(nav),
        "asset_categories": cats,
        "fund_fees": {},
        "start_date": "2021-01-01",
        "end_date": "2024-12-31",
        "include_strategy_frontier": False,
    }
    client = TestClient(app)
    for links in ({}, {"copy": "E"}):
        response = client.post(
            "/api/analyze", json={**request, "substitute_for": links}
        )
        assert response.status_code == 200, response.text
        assert requests[-1] == ([c for c in nav if c != "copy"] if links else None)
        result = response.json()
        targets = result["target_candidates"]
        assert targets["default_candidate_id"] is None
        assert targets["primary_candidate_ids"] == [
            "path_conservative",
            "path_balanced",
            "path_growth",
        ]
        assert set(targets["candidates"]) == {
            "path_conservative",
            "path_balanced",
            "path_growth",
        }
        assert set(targets["legacy_candidates"]) == {
            "hierarchical_correlation",
            "mvo_minimum_variance",
            "erc_full_universe",
            "erc_risky_only",
        }
        assert len(targets["allocation_path"]["points"]) == 41
        assert len(result["duplicate_exposure_warnings"]) == (0 if links else 1)
        for point in [
            *targets["candidates"].values(),
            *targets["legacy_candidates"].values(),
            *result["efficient_frontier"],
        ]:
            assert point["risk_audit"]["status"] == "ok"
            assert sum(point["weights"].values()) == pytest.approx(1)
            if links:
                assert point["weights"].get("copy", 0) == 0
    monkeypatch.setattr(routes, "get_fund_data", lambda *args: (nav.tail(2), {}, []))
    fallback = client.post("/api/analyze", json=request).json()
    assert fallback["analysis_status"] == "target_only_fallback"
    assert (
        fallback["target_candidates"] is None
        and fallback["duplicate_exposure_warnings"] == []
    )


def test_solver_aligns_labelled_axes_and_rejects_invalid_correlation():
    corr = pd.DataFrame(
        [[1, 0.7, 0.3], [0.7, 1, -0.4], [0.3, -0.4, 1]],
        index=list("ABC"),
        columns=list("ABC"),
    )
    expected = solve_correlation_erc(corr)
    assert solve_correlation_erc(corr.loc[["C", "A", "B"]]) == expected
    for bad in [corr.rename(index={"A": "outside"}), [[1, 1.1], [1.1, 1]], [[-1]]]:
        with pytest.raises(ValueError):
            solve_correlation_erc(bad)


@pytest.mark.parametrize(
    "bad_code,status,coverage",
    [
        ("copy", "partial", True),
        ("copy", "verified", False),
        ("E", "verified", False),
    ],
)
@pytest.mark.parametrize("replay", [False, True])
def test_analyze_quality_follows_strategic_exposure(
    monkeypatch, market, bad_code, status, coverage, replay
):
    nav, cats = market
    nav = nav.assign(copy=nav["E"])
    nav.loc[nav.index[:18], "copy"] = np.nan
    cats = {**cats, "copy": "equity"}
    quality = dict.fromkeys(nav, ReturnQuality("verified", True))
    quality[bad_code] = ReturnQuality(status, coverage)
    nav.attrs["monthly_total_return"] = nav.copy()
    # Unit NAV alone omits fund distributions. The estimator must use total returns.
    nav["E"] = 1.0
    nav.attrs["return_quality"] = quality
    monkeypatch.setattr(routes, "get_fund_data", lambda *args, **kwargs: (nav, {}, []))
    estimate = Mock(wraps=routes.estimation_total_return_nav)
    monkeypatch.setattr(routes, "estimation_total_return_nav", estimate)
    request = {
        "fund_codes": list(nav),
        "asset_categories": cats,
        "substitute_for": {"copy": "E"},
        "target_weights": {"E": 1},
        "fund_fees": {},
        "start_date": "2021-01-01",
        "end_date": "2024-12-31",
        "include_strategy_frontier": replay,
        "apply_fund_fees_to_history": True,
    }
    response = TestClient(app).post("/api/analyze", json=request)
    assert response.status_code == 200, response.text
    payload = response.json()
    if bad_code == "E":
        estimate.assert_not_called()
        assert payload["analysis_status"] == "target_only_fallback"
        assert payload["blocked_fund_codes"] == ["E"]
        assert payload["fallback_target"]["weights"] == {"E": 1}
        assert (
            payload["target_candidates"] is None
            and not payload["duplicate_exposure_warnings"]
        )
    else:
        estimate.assert_called_once_with(
            nav, allow_degraded_research=False, required_codes=list(market[0])
        )
        candidates = payload["target_candidates"]["candidates"]
        legacy = payload["target_candidates"]["legacy_candidates"]
        assert payload["target_candidates"]["default_candidate_id"] is None
        assert len(candidates) == 3
        assert len(legacy) == 4
        assert all(
            c["optimality_verified"] and c["weights"]["copy"] == 0
            for c in [*candidates.values(), *legacy.values()]
        )
        expected = build_hierarchical_correlation_candidate(*market)
        for code, weight in expected["weights"].items():
            assert legacy["hierarchical_correlation"]["weights"][code] == pytest.approx(
                weight
            )
        assert payload["strategy_frontier"] == []
        assert any("替代标的" in w and "copy" in w for w in payload["warnings"])
