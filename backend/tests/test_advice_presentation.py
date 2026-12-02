"""Advice rendering must preserve each fund's independent execution state."""

from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import Mock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api import routes
from api.presentation import _overweight_hold_reason, build_fund_advice
from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month
from main import app


def reserve_repair_plan():
    return plan_month(
        columns=["A", "B"],
        state=PortfolioState({"A": 100, "B": 900}, cash=0),
        strategy=StrategySpec("confirmed", {"A": 0.5, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0,
            minimum_cash_reserve=500,
            sell_fees={"A": 0, "B": 0.01},
        ),
        as_of="2026-10-01",
    )


def test_underweight_reserve_repair_fund_can_be_rendered_first():
    execution = reserve_repair_plan()
    assert execution.funds["A"].gap > 0
    assert execution.funds["A"].allocation_state == "RESERVE_REPAIR"

    advice = build_fund_advice(
        execution, ["A", "B"], {}, {}, {}, execution.allocation_diagnostics
    )

    assert advice[0]["action"] == "Sell"
    assert advice[0]["amount"] == pytest.approx(100)
    assert advice[0]["limit_applied"] is False
    assert advice[1]["limit_applied"] is False


def test_reserve_repair_row_does_not_inherit_previous_funds_limit_flag():
    execution = reserve_repair_plan()
    repair_fund = execution.funds["A"]
    capped_buy = replace(
        repair_fund,
        code="capped",
        current_holding=0,
        target_holding=100,
        executable_holding=50,
        allocation_state="ACTIVE",
        gross_buy=50,
        gross_sell=0,
        net_sell_proceeds=0,
    )
    # Render independently sourced execution rows to check per-row isolation.
    execution = replace(execution, funds={"capped": capped_buy, "A": repair_fund})

    advice = build_fund_advice(
        execution,
        ["capped", "A"],
        {},
        {"capped": 50},
        {},
        execution.allocation_diagnostics,
    )

    assert advice[0]["limit_applied"] is True
    assert advice[1]["action"] == "Sell"
    assert advice[1]["limit_applied"] is False


@pytest.mark.parametrize("funded", [True, False], ids=["all-buckets", "zero-wealth"])
def test_current_recommendation_reports_executable_weights(monkeypatch, funded):
    nav = pd.DataFrame(
        {"A": [1.0], "RiskFree": [1.0]}, index=[pd.Timestamp("2025-06-30")]
    )
    monkeypatch.setattr(
        routes, "get_fund_data", lambda *args: (nav, {"A": "Fund A"}, [])
    )
    store = Mock()
    store.save_decision.return_value = "offline-decision"
    monkeypatch.setattr(routes, "default_audit_store", lambda: nullcontext(store))
    request = {
        "fund_codes": ["A"],
        "weights": {"A": 0.5, "RiskFree": 0.5},
        "monthly_budget": 0,
        "rebalance_enabled": False,
    }
    if funded:
        request.update(
            current_holdings={"A": 300, "RiskFree": 400},
            current_cash=150,
            pending_sale_proceeds=100,
            monthly_budget=200,
            minimum_cash_reserve=50,
            buy_fee={"A": 0.01},
        )

    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=request)

    assert response.status_code == 200, response.text
    result = response.json()
    wealth = result["projected_total_wealth"]
    rows = result["fund_advice"]
    assert [row["code"] for row in rows] == ["A", "RiskFree", "Cash"] + (
        ["PendingCash"] if funded else []
    )
    if funded:
        assert result["transaction_fees"] > 0
        assert wealth == pytest.approx(1150 - result["transaction_fees"])
        assert all(row["executable_holding"] > 0 for row in rows)
        assert sum(row["executable_weight"] for row in rows) == pytest.approx(
            1.0, abs=1e-12, rel=0
        )
    else:
        assert wealth == 0
    for row in rows:
        expected = row["executable_holding"] / wealth if funded else 0.0
        assert type(row["executable_weight"]) is float
        assert row["executable_weight"] == expected


@pytest.mark.parametrize("overweight", ["A", "RiskFree"])
def test_current_recommendation_identifies_overweight_hold_for_localization(
    monkeypatch, overweight
):
    nav = pd.DataFrame(
        {"A": [1.0], "RiskFree": [1.0]}, index=[pd.Timestamp("2025-06-30")]
    )
    monkeypatch.setattr(routes, "get_fund_data", lambda *args: (nav, {}, []))
    store = Mock()
    store.save_decision.return_value = "offline-decision"
    monkeypatch.setattr(routes, "default_audit_store", lambda: nullcontext(store))
    request = {
        "fund_codes": ["A"],
        "weights": {"A": 0.5, "RiskFree": 0.5},
        "monthly_budget": 0,
        "current_holdings": {overweight: 1000},
        "rebalance_enabled": False,
    }
    response = TestClient(app).post("/api/current_recommendation", json=request)
    assert response.status_code == 200, response.text
    rows = {row["code"]: row for row in response.json()["fund_advice"]}
    assert rows[overweight]["action"] == "Hold"
    assert rows[overweight]["reason_code"] == "hold_rebalance_disabled"
    assert rows["Cash"]["reason_code"] is None


@pytest.mark.parametrize(
    "status,decision,triggered,expected",
    [
        ("disabled", "policy_hold", [], "hold_rebalance_disabled"),
        (
            "awaiting_existing_orders",
            "deferred_by_priority",
            [],
            "hold_awaiting_existing_orders",
        ),
        (
            "cash_repair_or_exit_first",
            "deferred_by_priority",
            [],
            "hold_cash_repair_or_exit_first",
        ),
        (
            "no_allocatable_capital",
            "deferred_by_priority",
            [],
            "hold_no_allocatable_capital",
        ),
        ("within_band", "policy_hold", [], "hold_within_overweight_band"),
        (
            "solver_fallback",
            "planner_unexecutable",
            ["other"],
            "hold_within_overweight_band",
        ),
        (
            "rebalance_planned",
            "rebalance_planned",
            ["A"],
            "hold_planner_triggered_generic",
        ),
        *[
            (status, "planner_unexecutable", ["A"], f"hold_planner_{status}")
            for status in (
                "purchase_capacity_or_redemption_limited",
                "rounded_purchase_capacity_insufficient",
                "rounded_sale_search_limit_reached",
                "no_post_fee_tracking_improvement",
                "solver_fallback",
                "solver_residual_failed",
            )
        ],
    ],
)
def test_overweight_hold_reason_contract(status, decision, triggered, expected):
    code, label = _overweight_hold_reason(
        {
            "status": status,
            "policy_decision": decision,
            "triggered_exposures": triggered,
        },
        "A",
    )
    assert code == expected and label
