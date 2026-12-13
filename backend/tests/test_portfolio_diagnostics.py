"""Tests for portfolio drift comparison, hidden risk radar, and get_portfolio_diagnostics."""

import math
import sqlite3
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from agent.context_summary import format_context_header
from agent.portfolio_diagnostics_tool import DIAGNOSTICS_TOOL
from agent.read_tools import HISTORY_TOOL, RECONCILIATION_TOOL
from agent.tools import execute_bounded
from agent.workbench_context import WorkbenchContext
from api import routes
from core.audit_store import AuditStore
from core.domain import ReturnQuality
from main import app
from tests import agent_fixtures
from tests.agent_fixtures import audit_tables

common_recommendation = agent_fixtures.common_recommendation


def _rich_nav(days: int = 270) -> pd.DataFrame:
    dates = pd.bdate_range("2025-10-01", periods=days)
    rng = np.random.default_rng(42)
    base = rng.normal(0.0004, 0.015, size=days)
    # B is highly correlated (>0.95) with A; C is negatively/low correlated bond-like
    a_ret = base
    b_ret = base * 0.98 + rng.normal(0.0, 0.002, size=days)
    c_ret = rng.normal(0.0001, 0.002, size=days)
    nav = pd.DataFrame(
        {
            "A": np.cumprod(1 + a_ret),
            "B": np.cumprod(1 + b_ret),
            "C": np.cumprod(1 + c_ret),
            "RiskFree": np.cumprod(1 + np.full(days, 0.00008)),
        },
        index=dates,
    )
    nav.attrs["return_quality"] = {
        code: ReturnQuality("verified", True) for code in nav.columns
    }
    return nav


def _post_plan(monkeypatch, nav, payload, timestamp_str):
    clock = Mock(wraps=pd)
    clock.Timestamp.now.return_value = pd.Timestamp(timestamp_str)
    monkeypatch.setattr(routes, "pd", clock)
    names = {c: f"Fund {c}" for c in nav.columns if c != "RiskFree"}
    monkeypatch.setattr(routes, "get_fund_data", Mock(return_value=(nav, names, [])))
    with TestClient(app) as client:
        resp = client.post("/api/current_recommendation", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _context_for(result, payload, *, signals=None):
    assets = [
        {
            "code": code,
            "name": result["fund_names"].get(code),
            "category": cat,
            "substitute_for": None,
        }
        for code, cat in result["asset_categories"].items()
    ]
    return WorkbenchContext.model_validate(
        {
            "version": 1,
            "language": "zh",
            "stage": "recommendation",
            "assets": assets,
            "confirmed_target_weights": payload["weights"],
            "plan": {
                "status": "current",
                "decision_hash": result["decision_hash"],
                "meta": {"assets": assets},
            },
            "analysis": None,
            "budget": {
                "monthly_budget": payload["monthly_budget"],
                "current_cash": payload.get("current_cash", 0.0),
                "available_existing_cash": payload.get("available_existing_cash", 0.0),
                "minimum_cash_reserve": payload.get("minimum_cash_reserve", 0.0),
            },
            "backtest": None,
            "status_signals": signals,
        }
    )


def test_diagnostics_tool_is_strictly_read_only_and_enriches_reconciliation(
    monkeypatch, common_recommendation
):
    path, _, _, context, get_data = common_recommendation
    ledger_before = audit_tables(path), path.read_bytes()

    open_sqlite = sqlite3.connect

    def read_only_connect(database, **kwargs):
        assert database == f"{path.resolve().as_uri()}?mode=ro"
        assert kwargs["uri"] is True
        return open_sqlite(database, **kwargs)

    def forbid(*args, **kwargs):
        pytest.fail("Read-only tools must never fetch live data or write audit ledger")

    with monkeypatch.context() as checked:
        checked.setattr(routes, "get_fund_data", forbid)
        checked.setattr(AuditStore, "__init__", forbid)
        checked.setattr(sqlite3, "connect", read_only_connect)
        diag = execute_bounded(DIAGNOSTICS_TOOL, context, {})
        recon = execute_bounded(RECONCILIATION_TOOL, context, {"scope": "all"})

    assert (audit_tables(path), path.read_bytes()) == ledger_before
    assert get_data.call_count == 1
    assert diag.status == "ok", diag.error
    assert diag.data["drift_vs_previous"]["status"] == "no_previous_plan"
    assert diag.data["unspent_breakdown"]["limited_assets"]
    assert diag.data["unspent_breakdown"]["limited_assets"][0]["code"] == "Z"
    assert diag.data["unspent_breakdown"]["limited_assets"][0]["limit_applied"] is True
    assert "decision_hash" not in diag.model_data

    assert recon.status == "ok", recon.error
    assert recon.model_data["asset_names"]["Z"] == "Fund Z"
    recon_wire = str(recon.model_data)
    diag_wire = str(diag.model_data)
    assert "current_holding" not in recon_wire
    assert "current_holding" not in diag_wire
    # Privacy regression: exact per-asset weights must never be sent to cloud model
    for forbidden in (
        "executable_weight",
        "projected_weight",
        "combined_projected_weight",
        "projected_exposure",
    ):
        assert f"'{forbidden}'" not in diag_wire


def test_cross_month_drift_narrowed_widened_and_hidden_risks(monkeypatch, tmp_path):
    path = tmp_path / "audit.sqlite3"
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(path))
    nav = _rich_nav()
    base_payload = {
        "fund_codes": ["A", "B", "C"],
        "weights": {"A": 0.45, "B": 0.35, "C": 0.20},
        "current_holdings": {"A": 8000.0, "B": 1000.0, "C": 1000.0},
        "current_cash": 500.0,
        "monthly_budget": 1000.0,
        "minimum_cash_reserve": 500.0,
        "rebalance_enabled": False,
        "asset_categories": {"A": "equity", "B": "equity", "C": "bond"},
    }
    first_result = _post_plan(
        monkeypatch, nav, base_payload, "2026-10-29T12:00:00+08:00"
    )
    # Second month with much larger contribution toward target -> drift narrows
    second_payload = {
        **base_payload,
        "current_holdings": {"A": 8000.0, "B": 4000.0, "C": 2500.0},
        "monthly_budget": 3000.0,
    }
    second_result = _post_plan(
        monkeypatch, nav, second_payload, "2026-11-29T12:00:00+08:00"
    )
    ctx2 = _context_for(second_result, second_payload)
    diag2 = execute_bounded(
        DIAGNOSTICS_TOOL,
        ctx2,
        {"include_previous_comparison": True, "window_months": 6},
    )
    assert diag2.status == "ok", diag2.error
    prev_cmp = diag2.data["drift_vs_previous"]
    assert prev_cmp["status"] == "compared"
    assert prev_cmp["same_target_weights"] is True
    assert prev_cmp["direction"] == "narrowed"
    assert prev_cmp["l1_weight_drift_delta"] < 0

    # Verify get_decision_history compare also exposes drift direction
    hist = execute_bounded(
        HISTORY_TOOL,
        ctx2,
        {"mode": "compare", "historical_decision_hash": first_result["decision_hash"]},
    )
    assert hist.status == "ok", hist.error
    assert hist.data["comparison"]["delta"]["drift_direction"] == "narrowed"
    assert hist.data["comparison"]["delta"]["same_target_weights"] is True

    # Verify high-correlation overlap ("fake diversification") is detected between A and B
    kinds = [finding["kind"] for finding in diag2.data["risk_findings"]]
    assert "high_correlation_overlap" in kinds
    overlap = next(
        f
        for f in diag2.data["risk_findings"]
        if f["kind"] == "high_correlation_overlap"
    )
    assert set(overlap["affected_codes"]) == {"A", "B"}
    assert overlap["is_historical_estimate"] is True
    assert overlap["evidence"]["correlation"] >= 0.80

    # Verify volatility/drawdown hotspot is tagged as historical estimate
    assert "volatility_drawdown_hotspot" in kinds
    hotspot = next(
        f
        for f in diag2.data["risk_findings"]
        if f["kind"] == "volatility_drawdown_hotspot"
    )
    assert hotspot["is_historical_estimate"] is True
    assert math.isfinite(hotspot["evidence"]["max_drawdown"])

    # Third month: changed target weights & cash reserve shortfall -> shortfall is top risk
    third_payload = {
        **second_payload,
        "weights": {"A": 0.70, "B": 0.15, "C": 0.15},
        "current_cash": 100.0,
        "minimum_cash_reserve": 2000.0,
        "monthly_budget": 100.0,
    }
    third_result = _post_plan(
        monkeypatch, nav, third_payload, "2026-12-10T12:00:00+08:00"
    )
    ctx3 = _context_for(third_result, third_payload)
    diag3 = execute_bounded(DIAGNOSTICS_TOOL, ctx3, {})
    assert diag3.status == "ok", diag3.error
    assert diag3.data["drift_vs_previous"]["same_target_weights"] is False
    assert diag3.data["top_hidden_risk"]["kind"] == "cash_reserve_shortfall"

    # Earliest plan (first_result) MUST NOT compare against newer future plans (second/third)
    ctx1 = _context_for(first_result, base_payload)
    diag1 = execute_bounded(DIAGNOSTICS_TOOL, ctx1, {})
    assert diag1.status == "ok", diag1.error
    assert diag1.data["drift_vs_previous"]["status"] == "no_previous_plan"
    assert diag1.data["drift_vs_previous"]["previous_decision_hash"] is None


def test_extract_recorded_drift_handles_malformed_and_non_finite_json():
    from core.portfolio_diagnostics import extract_recorded_drift

    for bad_in, bad_out in (
        ("null", "null"),
        ("[]", "{}"),
        ("{}", '{"execution_plan":{"funds":{"A":{"current_holding":NaN}}}}'),
    ):
        res = extract_recorded_drift(bad_in, bad_out)
        assert res == {
            "l1_weight_drift_after": None,
            "max_abs_weight_drift_after": None,
            "target_reached": None,
            "unspent_amount": None,
        }


def test_context_header_is_sanitized_and_includes_signals(common_recommendation):
    _, payload, result, _, _ = common_recommendation
    ctx = _context_for(
        result,
        payload,
        signals=["plan_ready", "purchase_limit_applied"],
    )
    header = format_context_header(ctx)
    assert "stage: recommendation; plan: current." in header
    assert "confirmed_target: yes" in header
    assert "Active workbench signals: plan_ready, purchase_limit_applied." in header
    # Must never leak raw monetary amounts into the turn header
    assert "3000" not in header and "600" not in header and "500" not in header
