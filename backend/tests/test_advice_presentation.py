"""Advice rendering must preserve each fund's independent execution state."""

from dataclasses import replace

import pytest

from api.presentation import build_fund_advice
from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month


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
