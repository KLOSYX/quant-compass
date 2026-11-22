"""Batch 1 audit regression tests (#1, #2, #7, #12, #13) and deterministic snapshots."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from core.backtest import (
    backtest_dca,
    backtest_fixed_target,
    backtest_lump_sum,
)
from core.cash_carryover import (
    settle_opening_sale_proceeds,
    update_reusable_cash_after_execution,
)
from core.data import _get_fund_nav
from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month
from core.domain import CorporateAction, ReturnQuality
from core.execution import execute_monthly_plan
from core.ledger import AccountUnitLedger
from core.limits import max_executable_period_buy
from core.walk_forward import evaluate_executable_walk_forward
from main import app

client = TestClient(app)


# ---------------------------------------------------------------------------
# #1: Post-sell holdings used for aggregate risky gap (new money not blocked)
# ---------------------------------------------------------------------------


def test_exit_sale_unsettled_does_not_block_new_money_into_underweight_fund():
    """#1 reproduction: Exit A=1000 pending, new budget=100, B target=550, RF capped."""
    result = plan_month(
        columns=["A", "B", "RiskFree"],
        state=PortfolioState(
            holdings={"A": 1000.0, "B": 0.0, "RiskFree": 0.0}, cash=0.0
        ),
        strategy=StrategySpec("fixed", {"A": 0.0, "B": 0.5, "RiskFree": 0.5}),
        context=ExecutionContext(
            monthly_budget=100.0,
            allow_sales=True,
            exit_fund_codes=("A",),
            reuse_settled_sale_proceeds=False,
            investment_limits={"RiskFree": {"monthly_limit": 0.0}},
            rebalance_enabled=False,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(1000.0)
    assert result.funds["B"].gross_buy == pytest.approx(100.0)
    assert result.pending_sale_proceeds == pytest.approx(1000.0)
    assert result.cash_after == pytest.approx(0.0)
    assert abs(result.accounting_error) < 1e-6


def test_exit_sale_still_respects_cash_reserve_floor():
    """#1 invariant: post-sell gap must never spend cash reserved by minimum_cash_reserve."""
    result = execute_monthly_plan(
        fund_codes=["A", "B"],
        current_holdings={"A": 1000.0, "B": 0.0},
        target_holdings={"A": 0.0, "B": 550.0},
        target_weights={"A": 0.0, "B": 1.0},
        current_cash=0.0,
        monthly_budget=100.0,
        minimum_cash_reserve=100.0,
        exit_fund_codes=("A",),
        reuse_settled_sale_proceeds=False,
        buy_fees={},
        sell_fees={},
        investment_limits={},
        timestamp=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(1000.0)
    assert result.funds["B"].gross_buy == pytest.approx(0.0)
    assert result.cash_after == pytest.approx(100.0)
    assert result.cash_reserve_shortfall == pytest.approx(0.0)
    assert abs(result.accounting_error) < 1e-6


# ---------------------------------------------------------------------------
# #2: Two-stage conditional order verification & rounded sale back-solving
# ---------------------------------------------------------------------------


def test_rebalance_does_not_sell_when_only_new_money_buys_and_no_conditional_buys_exist():
    """#1+#2 counterexample: A=1000, new=100, target A/B/RF=900/100/100, RF capped."""
    result = plan_month(
        columns=["A", "B", "RiskFree"],
        state=PortfolioState(
            holdings={"A": 1000.0, "B": 0.0, "RiskFree": 0.0}, cash=0.0
        ),
        strategy=StrategySpec(
            "fixed",
            {"A": 900.0 / 1100.0, "B": 100.0 / 1100.0, "RiskFree": 100.0 / 1100.0},
        ),
        context=ExecutionContext(
            monthly_budget=100.0,
            investment_limits={"RiskFree": {"monthly_limit": 0.0}},
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(0.0)
    assert result.pending_sale_proceeds == pytest.approx(0.0)
    rebal = result.allocation_diagnostics["rebalancing"]
    assert rebal["status"] == "rounded_purchase_capacity_insufficient"
    assert not rebal.get("conditional_buys_after_settlement")


def test_rebalance_rejects_sale_when_post_settlement_order_is_below_min_purchase():
    """#2 min_purchase_amount counterexample: A=200, new=100, 50/50, min_purchase=100."""
    result = plan_month(
        columns=["A", "B"],
        state=PortfolioState(holdings={"A": 200.0, "B": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=100.0,
            min_purchase_amount=100.0,
            amount_step=0.01,
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    # Stage 1 buys B=100 with new money; Stage 2's 50 is < min_purchase_amount=100.
    assert result.funds["A"].gross_sell == pytest.approx(0.0)
    assert result.funds["B"].gross_buy == pytest.approx(100.0)
    assert result.pending_sale_proceeds == pytest.approx(0.0)
    assert (
        result.allocation_diagnostics["rebalancing"]["status"]
        == "rounded_purchase_capacity_insufficient"
    )


def test_rebalance_scales_sale_to_rounded_step_capacity_instead_of_aborting():
    """#2 amount_step=1 reproduction: A=1001, 50/50, step=1 -> sell 500, conditional buy 500."""
    result = plan_month(
        columns=["A", "B"],
        state=PortfolioState(holdings={"A": 1001.0, "B": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            amount_step=1.0,
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(500.0)
    assert result.pending_sale_proceeds == pytest.approx(500.0)
    rebal = result.allocation_diagnostics["rebalancing"]
    assert rebal["status"] == "rebalance_planned"
    assert rebal["conditional_buys_after_settlement"] == {"B": pytest.approx(500.0)}
    assert abs(result.accounting_error) < 1e-6


def test_rebalance_scales_sale_with_sell_fee_and_ten_yuan_step():
    """#2 fee + step=10 + multi-fund receiving: no stranded proceeds, strictly improves L1."""
    result = plan_month(
        columns=["A", "B", "C"],
        state=PortfolioState(holdings={"A": 3005.0, "B": 0.0, "C": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}),
        context=ExecutionContext(
            monthly_budget=0.0,
            sell_fees={"A": 0.005},
            buy_fees={"B": 0.001, "C": 0.001},
            amount_step=10.0,
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    rebal = result.allocation_diagnostics["rebalancing"]
    assert rebal["status"] == "rebalance_planned"
    cond = rebal["conditional_buys_after_settlement"]
    assert cond["B"] > 0 and cond["B"] % 10.0 == pytest.approx(0.0)
    assert cond["C"] > 0 and cond["C"] % 10.0 == pytest.approx(0.0)
    assert result.pending_sale_proceeds <= sum(cond.values()) + 0.01
    assert abs(result.accounting_error) < 1e-6


def test_rebalance_reports_no_post_fee_tracking_improvement_when_fees_negate_benefit(
    monkeypatch,
):
    """#2 explicit branch: absorption passes, but fees make post-settlement L1 worse."""
    monkeypatch.setattr(
        "core.decision.plan_rebalance_sales",
        lambda **kwargs: ({"A": 15.0}, {"status": "rebalance_planned", "band": 0.001}),
    )
    result = plan_month(
        columns=["A", "B", "C"],
        state=PortfolioState(holdings={"A": 505.0, "B": 495.0, "C": 1000.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.25, "B": 0.25, "C": 0.50}),
        context=ExecutionContext(
            monthly_budget=0.0,
            sell_fees={"A": 0.5},
            buy_fees={"B": 0.5},
            rebalance_enabled=True,
            rebalance_band=0.001,
        ),
        as_of=date(2026, 9, 19),
    )

    # Selling A=15 (net 7.5) to buy B=7.5 (net 5.0) pays 10.0 in fees, raising
    # fee-adjusted L1 deviation from 10.0 to 15.0 -> rejected cleanly.
    assert result.funds["A"].gross_sell == pytest.approx(0.0)
    assert (
        result.allocation_diagnostics["rebalancing"]["status"]
        == "no_post_fee_tracking_improvement"
    )


def test_rebalance_distinguishes_search_limit_reached_from_market_limit(monkeypatch):
    """#2 explicit branch: hitting iteration cap is reported separately from market cap."""
    monkeypatch.setattr("core.decision.MAX_ROUNDED_SALE_SEARCH_ITERATIONS", 1)
    monkeypatch.setattr(
        "core.decision.plan_rebalance_sales",
        lambda **kwargs: ({"A": 500.0}, {"status": "rebalance_planned", "band": 0.02}),
    )

    def fake_two_stage(candidate_sales, **kwargs):
        # Simulate non-convergent net proceeds > sale_funded_buys every iteration.
        amount = next(iter(candidate_sales.values()))
        unsettled = execute_monthly_plan(
            **{
                **kwargs["execution_kwargs"],
                "planned_sales": candidate_sales,
                "reuse_settled_sale_proceeds": False,
            }
        )
        return (
            unsettled,
            max(1.0, amount - 5.0),
            {"B": max(1.0, amount - 5.0)},
            {"A": 1000.0 - amount, "B": max(1.0, amount - 5.0)},
            0.0,
            "standard",
        )

    monkeypatch.setattr("core.decision._evaluate_two_stage_rebalance", fake_two_stage)
    result = plan_month(
        columns=["A", "B"],
        state=PortfolioState(holdings={"A": 1000.0, "B": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(0.0)
    assert (
        result.allocation_diagnostics["rebalancing"]["status"]
        == "rounded_sale_search_limit_reached"
    )


def test_rebalance_respects_daily_limit_below_min_purchase_amount():
    """#2 P1 review counterexample: B daily_limit=50 < min_purchase=100 across 2 days -> sell 0."""
    result = plan_month(
        columns=["A", "B"],
        state=PortfolioState(holdings={"A": 1000.0, "B": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            min_purchase_amount=100.0,
            amount_step=0.01,
            planned_purchase_days=2,
            investment_limits={"B": {"daily_limit": 50.0}},
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(0.0)
    assert result.pending_sale_proceeds == pytest.approx(0.0)
    rebal = result.allocation_diagnostics["rebalancing"]
    assert not rebal.get("conditional_buys_after_settlement")


def test_rebalance_caps_sale_by_daily_step_rounded_capacity_not_raw_daily_sum():
    """#2 P1 review counterexample: B daily_limit=150, step=100, 2 days -> max 200 (not 300)."""
    result = plan_month(
        columns=["A", "B"],
        state=PortfolioState(holdings={"A": 1000.0, "B": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            min_purchase_amount=0.0,
            amount_step=100.0,
            planned_purchase_days=2,
            investment_limits={"B": {"daily_limit": 150.0}},
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(200.0)
    assert result.pending_sale_proceeds == pytest.approx(200.0)
    rebal = result.allocation_diagnostics["rebalancing"]
    assert rebal["status"] == "rebalance_planned"
    assert rebal["conditional_buys_after_settlement"] == {"B": pytest.approx(200.0)}


def test_multi_day_order_packer_avoids_infeasible_min_purchase_gap():
    """daily_limit=120, min_purchase=100, step=10, 2 days: 150 is infeasible -> 120."""
    feasible = max_executable_period_buy(
        150.0,
        {"daily_limit": 120.0},
        timestamp=date(2026, 9, 19),
        planned_purchase_days=2,
        min_purchase_amount=100.0,
        amount_step=10.0,
    )
    assert feasible == pytest.approx(120.0)
    feasible_two_days = max_executable_period_buy(
        210.0,
        {"daily_limit": 120.0},
        timestamp=date(2026, 9, 19),
        planned_purchase_days=2,
        min_purchase_amount=100.0,
        amount_step=10.0,
    )
    assert feasible_two_days == pytest.approx(210.0)


def test_rebalance_concentrates_conditional_buy_when_split_falls_below_min_purchase():
    """#2 P2 review counterexample: A=200 (max redeem 100), B/C targets 100 each, min=100."""
    result = plan_month(
        columns=["A", "B", "C"],
        state=PortfolioState(holdings={"A": 200.0, "B": 0.0, "C": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.0, "B": 0.5, "C": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            redemption_limits={"A": 100.0},
            min_purchase_amount=100.0,
            amount_step=0.01,
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_sell == pytest.approx(100.0)
    assert result.pending_sale_proceeds == pytest.approx(100.0)
    rebal = result.allocation_diagnostics["rebalancing"]
    assert rebal["status"] == "rebalance_planned"
    assert rebal["conditional_allocation_mode"] == "concentrated_min_purchase_fallback"
    assert rebal["conditional_buys_after_settlement"] == {"B": pytest.approx(100.0)}
    assert abs(result.accounting_error) < 1e-6


def test_rebalance_deducts_stage1_as_legal_daily_batches_not_illegal_split():
    """#2 P1 review counterexample: A=400, new=200, B daily=150, min=100, step=50, 2 days.

    Stage 1's 200 can only execute as 100+100 across the 2 days, leaving 50+50 (<100),
    so Stage 2 cannot place another 100 order -> A must sell 0, B buys 200 with new money.
    """
    result = plan_month(
        columns=["A", "B"],
        state=PortfolioState(holdings={"A": 400.0, "B": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=200.0,
            min_purchase_amount=100.0,
            amount_step=50.0,
            planned_purchase_days=2,
            investment_limits={"B": {"daily_limit": 150.0}},
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["B"].gross_buy == pytest.approx(200.0)
    assert result.funds["A"].gross_sell == pytest.approx(0.0)
    assert result.pending_sale_proceeds == pytest.approx(0.0)
    assert result.cash_after == pytest.approx(0.0)
    assert (
        result.allocation_diagnostics["rebalancing"]["status"]
        == "rounded_purchase_capacity_insufficient"
    )


def test_new_money_uses_concentrated_min_purchase_before_evaluating_sales():
    """#2 P1 review counterexample: A=200, new=100, A/B/C targets 100 each, min=100."""
    # 1) With rebalancing disabled, new money must still buy B=100 instead of idling.
    no_rebal = plan_month(
        columns=["A", "B", "C"],
        state=PortfolioState(holdings={"A": 200.0, "B": 0.0, "C": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}),
        context=ExecutionContext(
            monthly_budget=100.0,
            min_purchase_amount=100.0,
            amount_step=0.01,
            rebalance_enabled=False,
        ),
        as_of=date(2026, 9, 19),
    )
    assert no_rebal.funds["B"].gross_buy == pytest.approx(100.0)
    assert no_rebal.funds["C"].gross_buy == pytest.approx(0.0)
    assert no_rebal.funds["A"].gross_sell == pytest.approx(0.0)
    assert no_rebal.cash_after == pytest.approx(0.0)
    assert (
        no_rebal.allocation_diagnostics["allocation_mode"]
        == "concentrated_min_purchase_fallback"
    )

    # 2) With rebalancing enabled, new money buys B=100 immediately, A sells 100,
    #    and settled proceeds conditionally buy C=100 (no idle new cash!).
    with_rebal = plan_month(
        columns=["A", "B", "C"],
        state=PortfolioState(holdings={"A": 200.0, "B": 0.0, "C": 0.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}),
        context=ExecutionContext(
            monthly_budget=100.0,
            min_purchase_amount=100.0,
            amount_step=0.01,
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )
    assert with_rebal.funds["B"].gross_buy == pytest.approx(100.0)
    assert with_rebal.funds["A"].gross_sell == pytest.approx(100.0)
    assert with_rebal.cash_after == pytest.approx(0.0)
    assert with_rebal.pending_sale_proceeds == pytest.approx(100.0)
    assert with_rebal.allocation_diagnostics["rebalancing"][
        "conditional_buys_after_settlement"
    ] == {"C": pytest.approx(100.0)}


def test_min_purchase_seeding_rebalances_partial_buy_to_fund_second_receiver():
    """#2 P2 review counterexample: A=150, new=200, targets A/B/C=100/150/100, min=100.

    Proportional split gives B=120, C=80 (<100). Seeding minimum legal orders
    first buys B=100 and C=100 (Cash=0, L1=100) instead of B=150, C=0 (Cash=50, L1=150).
    """
    for rebalance_enabled in (False, True):
        result = plan_month(
            columns=["A", "B", "C"],
            state=PortfolioState(holdings={"A": 150.0, "B": 0.0, "C": 0.0}, cash=0.0),
            strategy=StrategySpec(
                "fixed",
                {"A": 100.0 / 350.0, "B": 150.0 / 350.0, "C": 100.0 / 350.0},
            ),
            context=ExecutionContext(
                monthly_budget=200.0,
                min_purchase_amount=100.0,
                amount_step=0.01,
                rebalance_enabled=rebalance_enabled,
                rebalance_band=0.02,
            ),
            as_of=date(2026, 9, 19),
        )
        assert result.funds["B"].gross_buy == pytest.approx(100.0)
        assert result.funds["C"].gross_buy == pytest.approx(100.0)
        assert result.funds["A"].gross_sell == pytest.approx(0.0)
        assert result.cash_after == pytest.approx(0.0)
        assert (
            result.allocation_diagnostics["allocation_mode"]
            == "concentrated_min_purchase_fallback"
        )


# ---------------------------------------------------------------------------
# #7: Per-observation absolute reconciliation error bound & precision basis
# ---------------------------------------------------------------------------


def test_reconciliation_rejects_missing_8pct_dividend_even_with_round_float_nav(
    monkeypatch,
):
    """#7 anti-false-pass: float 1.1000 (1.1) with 8% missing dividend must be partial."""
    dates = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07"])
    frames = {
        "单位净值走势": pd.DataFrame(
            {"净值日期": dates, "单位净值": [1.1000, 1.0200, 1.0300]}
        ),
        "累计净值走势": pd.DataFrame(
            {"净值日期": dates, "累计净值": [1.1000, 1.1080, 1.1180]}
        ),
        "分红送配详情": pd.DataFrame(),  # 0.088 (~8%) dividend missing
        "拆分详情": pd.DataFrame(),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames[indicator].copy(),
    )

    nav = _get_fund_nav("000001", "股票")
    quality = nav.attrs["return_quality"]
    assert quality.status == "partial"
    assert quality.reconciliation_error == pytest.approx(0.088, abs=1e-9)
    assert quality.reconciliation_tolerance < 0.001
    assert quality.reconciliation_error_unit == "per_share_nav_absolute"
    assert any("unit_nav:" in item for item in quality.reconciliation_precision_basis)
    assert any(
        "cumulative_nav:" in item for item in quality.reconciliation_precision_basis
    )


def test_reconciliation_requires_at_least_two_overlapping_dates(monkeypatch):
    """#7 minimum evidence: a single overlapping date has trivial 0 error -> partial."""
    frames = {
        "单位净值走势": pd.DataFrame(
            {"净值日期": pd.to_datetime(["2026-01-05"]), "单位净值": [1.0000]}
        ),
        "累计净值走势": pd.DataFrame(
            {"净值日期": pd.to_datetime(["2026-01-05"]), "累计净值": [1.0000]}
        ),
        "分红送配详情": pd.DataFrame(),
        "拆分详情": pd.DataFrame(),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames[indicator].copy(),
    )

    nav = _get_fund_nav("000002", "债券")
    quality = nav.attrs["return_quality"]
    assert quality.status == "partial"
    assert quality.reconciliation_error is None


def test_reconciliation_passes_across_orders_of_magnitude_with_normal_rounding(
    monkeypatch,
):
    """#7 anti-false-reject: NAV spanning 0.5 -> 5.0 with normal 4dp rounding reconciles."""
    dates = pd.to_datetime(["2026-01-05", "2026-02-05", "2026-03-05", "2026-04-05"])
    # True path: 0.5000 -> 1.2000 (ex-div 0.05) -> 5.0000 (ex-div 0.10) -> 5.1000
    # Add genuine <= 0.5 ULP (0.00004) display rounding differences on vendor series.
    frames = {
        "单位净值走势": pd.DataFrame(
            {
                "净值日期": dates,
                "单位净值": ["0.5000", "1.1500", "4.8500", "4.9500"],
            }
        ),
        "累计净值走势": pd.DataFrame(
            {
                "净值日期": dates,
                "累计净值": ["0.5000", "1.2000", "5.0001", "5.1001"],
            }
        ),
        "分红送配详情": pd.DataFrame(
            [
                {
                    "权益登记日": "2026-02-04",
                    "除息日": "2026-02-05",
                    "每10份分红": "每10份派现金0.5000元",
                    "分红发放日": "2026-02-06",
                },
                {
                    "权益登记日": "2026-03-04",
                    "除息日": "2026-03-05",
                    "每10份分红": "每10份派现金1.0000元",
                    "分红发放日": "2026-03-06",
                },
            ]
        ),
        "拆分详情": pd.DataFrame(),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames[indicator].copy(),
    )

    nav = _get_fund_nav("000003", "混合")
    quality = nav.attrs["return_quality"]
    assert quality.status == "reconciled"
    assert quality.reconciliation_error_unit == "per_share_nav_absolute"
    assert quality.reconciliation_error <= quality.reconciliation_tolerance
    assert any(
        "unit_nav:observed_text_4dp" in item
        for item in quality.reconciliation_precision_basis
    )
    assert any(
        "distribution:observed_text_4dp_div10" in item
        for item in quality.reconciliation_precision_basis
    )


def test_reconciliation_handles_mixed_historical_display_precision_per_date(
    monkeypatch,
):
    """#7 P2 review counterexample: unit ['1.0000','1.23','1.3456'] vs cum ['1.0000','1.2340','1.3456']."""
    dates = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07"])
    frames = {
        "单位净值走势": pd.DataFrame(
            {"净值日期": dates, "单位净值": ["1.0000", "1.23", "1.3456"]}
        ),
        "累计净值走势": pd.DataFrame(
            {"净值日期": dates, "累计净值": ["1.0000", "1.2340", "1.3456"]}
        ),
        "分红送配详情": pd.DataFrame(),
        "拆分详情": pd.DataFrame(),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames[indicator].copy(),
    )

    nav = _get_fund_nav("000004", "股票")
    quality = nav.attrs["return_quality"]
    assert quality.status == "reconciled"
    assert quality.reconciliation_error == pytest.approx(0.004, abs=1e-9)
    assert quality.reconciliation_tolerance == pytest.approx(0.00515, abs=1e-9)
    assert any(
        "unit_nav:observed_text_per_date_2to4dp" in item
        for item in quality.reconciliation_precision_basis
    )


def test_reconciliation_preserves_text_precision_row_by_row_in_mixed_type_column(
    monkeypatch,
):
    """#7 P2 review counterexample: unit [1.0, '1.23', '1.3456'] vs cum ['1.0000','1.2340','1.3456']."""
    dates = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07"])
    frames = {
        "单位净值走势": pd.DataFrame(
            {"净值日期": dates, "单位净值": [1.0, "1.23", "1.3456"]}
        ),
        "累计净值走势": pd.DataFrame(
            {"净值日期": dates, "累计净值": ["1.0000", "1.2340", "1.3456"]}
        ),
        "分红送配详情": pd.DataFrame(),
        "拆分详情": pd.DataFrame(),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames[indicator].copy(),
    )

    nav = _get_fund_nav("000005", "股票")
    quality = nav.attrs["return_quality"]
    assert quality.status == "reconciled"
    assert quality.reconciliation_error == pytest.approx(0.004, abs=1e-9)
    assert quality.reconciliation_tolerance == pytest.approx(0.00515, abs=1e-9)
    assert any(
        "unit_nav:mixed_text_and_float_per_date_2to4dp" in item
        for item in quality.reconciliation_precision_basis
    )


# ---------------------------------------------------------------------------
# #12: Limit-capped carryover, cross-month reserve-repair isolation & receivables
# ---------------------------------------------------------------------------


def test_lump_sum_carries_over_limit_capped_authorized_cash_and_preserves_idle_cash():
    """#12 limit carryover: 300 lump sum with 100/mo limit deploys 100/100/100; idle untouched."""
    dates = pd.date_range("2026-01-31", periods=3, freq="ME")
    nav = pd.DataFrame({"A": [1.0, 1.0, 1.0]}, index=dates)

    result = backtest_fixed_target(
        nav,
        {"A": 1.0},
        100.0,
        contributions={dates[0]: 300.0},
        initial_cash=1000.0,
        available_existing_cash=0.0,
        fund_investment_limits={"A": {"monthly_limit": 100.0}},
        rebalance_enabled=False,
    )

    months = ["2026-01", "2026-02", "2026-03"]
    buys = [result["execution"][m]["total_gross_buy"] for m in months]
    assert buys == [pytest.approx(100.0), pytest.approx(100.0), pytest.approx(100.0)]
    assert result["attribution"]["2026-03"]["A"] == pytest.approx(300.0)
    assert result["attribution"]["2026-03"]["Cash"] == pytest.approx(1000.0)
    assert result["execution"]["2026-03"]["reusable_cash_after"] == pytest.approx(0.0)


def test_reserve_repair_sale_proceeds_never_leak_authorization_to_later_cash_dividend():
    """#12 cross-month counterexample in both backtest_fixed_target and walk_forward."""
    dates = pd.to_datetime(["2026-01-31", "2026-02-28", "2026-03-31"])
    nav = pd.DataFrame({"A": [1.0, 1.0, 1.0]}, index=dates)
    daily_nav = pd.DataFrame(
        {"A": [1.0, 1.0, 1.0, 1.0, 1.0]},
        index=pd.to_datetime(
            ["2026-01-31", "2026-02-28", "2026-03-05", "2026-03-10", "2026-03-31"]
        ),
    )
    # 100 cash dividend paid in Month 3 on remaining 900 shares -> 100/900 per share
    dividend = CorporateAction(
        asset_code="A",
        kind="cash_distribution",
        record_date="2026-03-05",
        ex_date="2026-03-05",
        payment_date="2026-03-10",
        cash_per_share=100.0 / 900.0,
    )

    result = backtest_fixed_target(
        nav,
        {"A": 1.0},
        0.0,
        initial_holdings={"A": 1000.0},
        initial_cash=0.0,
        minimum_cash_reserve=100.0,
        rebalance_enabled=False,
        daily_nav=daily_nav,
        corporate_actions=(dividend,),
        account_distribution_policy="cash",
    )

    # Month 1: sells 100 to repair cash reserve -> pending 100, cash 0.
    m1 = result["execution"]["2026-01"]
    assert m1["total_gross_sell"] == pytest.approx(100.0)
    assert m1["pending_sale_proceeds"] == pytest.approx(100.0)
    assert m1["reusable_cash_after"] == pytest.approx(0.0)

    # Month 2: 100 reserve-repair proceeds settle into Cash -> fills reserve, reusable=0.
    m2 = result["execution"]["2026-02"]
    assert m2["total_gross_buy"] == pytest.approx(0.0)
    assert m2["cash_after"] == pytest.approx(100.0)
    assert m2["reusable_cash_after"] == pytest.approx(0.0)

    # Month 3: 100 cash dividend arrives -> Cash=200, MUST NOT trigger a buy!
    m3 = result["execution"]["2026-03"]
    assert m3["total_gross_buy"] == pytest.approx(0.0)
    assert m3["cash_after"] == pytest.approx(200.0)
    assert m3["reusable_cash_after"] == pytest.approx(0.0)
    assert result["final_value"] == pytest.approx(1100.0)

    # Verify identical cross-month isolation in evaluate_executable_walk_forward
    wf_dates = pd.date_range("2025-11-30", periods=5, freq="ME")
    wf_nav = pd.DataFrame({"A": [1.0] * 5}, index=wf_dates)
    wf_daily = pd.DataFrame(
        {"A": [1.0] * 7},
        index=pd.to_datetime(
            [
                "2025-11-30",
                "2025-12-31",
                "2026-01-31",
                "2026-02-28",
                "2026-03-05",
                "2026-03-10",
                "2026-03-31",
            ]
        ),
    )
    wf_result = evaluate_executable_walk_forward(
        wf_nav,
        {},
        monthly_investment=0.0,
        initial_holdings={"A": 1000.0},
        initial_cash=0.0,
        minimum_cash_reserve=100.0,
        min_train_months=2,
        rebalance_enabled=False,
        daily_nav=wf_daily,
        corporate_actions=(dividend,),
        account_distribution_policy="cash",
    )
    strat = wf_result["strategies"]["equal_weight_dca"]
    assert strat["final_cash"] == pytest.approx(200.0)
    assert strat["final_reusable_cash"] == pytest.approx(0.0)
    assert strat["final_wealth"] == pytest.approx(1100.0)


def test_combined_snapshot_reconciles_sale_repair_and_dividend_receivables():
    """#12 combined snapshot: ordinary sale + reserve-repair sale + unpaid dividend."""
    ledger = AccountUnitLedger.initialize(
        {"A": 500.0, "B": 0.0}, 0.0, {"A": 1.0, "B": 1.0}
    )

    # Accrue an ex-dividend unpaid cash distribution of 50.
    div = CorporateAction(
        asset_code="A",
        kind="cash_distribution",
        record_date="2026-01-10",
        ex_date="2026-01-11",
        payment_date="2026-02-10",
        cash_per_share=0.1,
    )
    ledger.accrue_distribution(div, eligible_shares=500.0)

    # Execute both reserve-repair (100) and explicit exit (200) -> 300 pending sale proceeds
    execution = execute_monthly_plan(
        fund_codes=["A", "B"],
        current_holdings={"A": 200.0, "B": 300.0},
        target_holdings={"A": 0.0, "B": 400.0},
        target_weights={"A": 0.0, "B": 1.0},
        current_cash=0.0,
        monthly_budget=0.0,
        minimum_cash_reserve=100.0,
        repair_cash_reserve=True,
        exit_fund_codes=("A",),
        reuse_settled_sale_proceeds=False,
        buy_fees={},
        sell_fees={},
        investment_limits={},
        timestamp=date(2026, 1, 31),
    )
    # Note: exit A=200 already covers reserve shortage=100, so let's test explicit mix:
    # A exits 200 (reinvestable), reserve is 300 -> B sells 100 for reserve repair!
    execution_mixed = execute_monthly_plan(
        fund_codes=["A", "B"],
        current_holdings={"A": 200.0, "B": 300.0},
        target_holdings={"A": 0.0, "B": 200.0},
        target_weights={"A": 0.0, "B": 1.0},
        current_cash=0.0,
        monthly_budget=0.0,
        minimum_cash_reserve=300.0,
        repair_cash_reserve=True,
        exit_fund_codes=("A",),
        reuse_settled_sale_proceeds=False,
        buy_fees={},
        sell_fees={},
        investment_limits={},
        timestamp=date(2026, 1, 31),
    )
    assert execution.pending_sale_proceeds == pytest.approx(200.0)
    assert execution_mixed.pending_sale_proceeds == pytest.approx(300.0)
    assert execution_mixed.reserve_repair_pending_proceeds == pytest.approx(100.0)

    ledger.apply_execution(execution_mixed, {"A": 1.0, "B": 1.0})

    # Total wealth counts all 3 receivables (200 exit + 100 repair + 50 dividend = 350).
    assert ledger.total_receivables() == pytest.approx(350.0)
    assert ledger.pending_sale_proceeds() == pytest.approx(300.0)
    assert ledger.pending_distribution_receivables() == pytest.approx(50.0)
    assert ledger.wealth({"A": 1.0, "B": 1.0}) == pytest.approx(200.0 + 350.0)

    # Opening settlement: 100 repair + 200 exit settle into Cash=300 (exactly fills 300 reserve).
    # Surplus above reserve is 0, so reusable_cash adds 0; dividend receivable stays 50!
    settlement = settle_opening_sale_proceeds(
        ledger, reusable_cash=0.0, minimum_cash_reserve=300.0
    )
    assert settlement.settled_reserve_repair == pytest.approx(100.0)
    assert settlement.settled_reinvestable == pytest.approx(200.0)
    assert settlement.added_reusable_cash == pytest.approx(0.0)
    assert ledger.cash == pytest.approx(300.0)
    assert ledger.pending_sale_proceeds() == pytest.approx(0.0)
    assert ledger.pending_distribution_receivables() == pytest.approx(50.0)

    # Now test when reserve=100 (already covered by 100 repair): the 200 exit adds 200 ONCE!
    ledger2 = AccountUnitLedger.initialize(
        {"A": 200.0, "B": 300.0}, 0.0, {"A": 1.0, "B": 1.0}
    )
    ledger2.accrue_distribution(div, eligible_shares=500.0)
    ledger2.apply_execution(execution_mixed, {"A": 1.0, "B": 1.0})
    settlement2 = settle_opening_sale_proceeds(
        ledger2, reusable_cash=0.0, minimum_cash_reserve=100.0
    )
    assert settlement2.added_reusable_cash == pytest.approx(200.0)
    assert settlement2.reusable_cash_after == pytest.approx(200.0)
    # Calling again adds 0 (settled once).
    settlement2_again = settle_opening_sale_proceeds(
        ledger2,
        reusable_cash=settlement2.reusable_cash_after,
        minimum_cash_reserve=100.0,
    )
    assert settlement2_again.added_reusable_cash == pytest.approx(0.0)
    assert settlement2_again.reusable_cash_after == pytest.approx(200.0)

    # Verify update_reusable_cash_after_execution never exceeds cash above reserve.
    after = update_reusable_cash_after_execution(
        reusable_cash_before=200.0,
        cash_before_contribution=300.0,
        monthly_investment=0.0,
        minimum_cash_reserve=100.0,
        execution=execution,
        ending_cash=100.0,
    )
    assert after == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# #13: Initial holdings validation, bool rejection, time slicing & zero budget
# ---------------------------------------------------------------------------


def test_backtest_direct_entries_reject_unknown_and_negative_holdings():
    dates = pd.date_range("2026-01-31", periods=3, freq="ME")
    nav = pd.DataFrame({"A": [1.0, 1.0, 1.0]}, index=dates)

    for fn in (backtest_lump_sum, backtest_dca, backtest_fixed_target):
        with pytest.raises(ValueError, match="UNKNOWN"):
            fn(nav, {"A": 1.0}, 100.0, initial_holdings={"A": 100.0, "UNKNOWN": 500.0})
        with pytest.raises(ValueError, match="initial_holdings.A"):
            fn(nav, {"A": 1.0}, 100.0, initial_holdings={"A": -50.0})
        with pytest.raises(ValueError, match="initial_holdings.A"):
            fn(nav, {"A": 1.0}, 100.0, initial_holdings={"A": True})

    wf_dates = pd.date_range("2025-10-31", periods=5, freq="ME")
    wf_nav = pd.DataFrame({"A": [1.0] * 5}, index=wf_dates)
    with pytest.raises(ValueError, match="initial_holdings.A"):
        evaluate_executable_walk_forward(
            wf_nav, {}, monthly_investment=100.0, initial_holdings={"A": True}
        )
    with pytest.raises(ValueError, match="initial_holdings.A"):
        evaluate_executable_walk_forward(
            wf_nav, {}, monthly_investment=100.0, initial_holdings={"A": np.bool_(True)}
        )


def test_backtest_fixed_target_slices_covariance_by_timestamp_not_row_position(
    monkeypatch,
):
    """#13 anti-look-ahead: estimation_nav missing leading rows must slice < timestamp."""
    dates = pd.date_range("2025-01-31", periods=6, freq="ME")
    nav = pd.DataFrame(
        {
            "A": [1.0, 1.01, 1.02, 1.03, 1.04, 1.05],
            "B": [1.0, 0.99, 1.01, 1.0, 1.02, 1.03],
        },
        index=dates,
    )
    # Intentionally drop first 2 rows from estimation_nav to create positional offset.
    short_estimation_nav = nav.iloc[2:].copy()
    observed_calls: list[tuple[pd.Timestamp, pd.Timestamp | None]] = []

    def spy_cov(history_df, columns, **kwargs):
        max_date = history_df.index.max() if not history_df.empty else None
        observed_calls.append((kwargs.get("_ts"), max_date))
        return None

    # Capture timestamp from plan_month alongside build_execution_covariance input.
    original_build = __import__(
        "core.backtest", fromlist=["build_execution_covariance"]
    ).build_execution_covariance

    seen_max_dates: list[pd.Timestamp | None] = []

    def recording_build(history_df, columns, **kwargs):
        seen_max_dates.append(history_df.index.max() if not history_df.empty else None)
        return original_build(history_df, columns, **kwargs)

    monkeypatch.setattr("core.backtest.build_execution_covariance", recording_build)

    backtest_fixed_target(
        nav,
        {"A": 0.5, "B": 0.5},
        100.0,
        estimation_nav=short_estimation_nav,
    )

    assert len(seen_max_dates) == len(dates)
    for decision_ts, max_hist_ts in zip(dates, seen_max_dates):
        if max_hist_ts is not None:
            assert max_hist_ts < decision_ts


def test_analyze_preserves_explicit_zero_monthly_investment(monkeypatch):
    """#13 zero budget: monthly_investment=0.0 must not be coerced to 1000.0."""
    dates = pd.date_range("2025-01-31", periods=6, freq="ME")
    nav = pd.DataFrame(
        {
            "A": [1.0, 1.02, 1.01, 1.04, 1.05, 1.07],
            "B": [1.0, 1.01, 1.03, 1.02, 1.04, 1.05],
        },
        index=dates,
    )
    nav.attrs["daily_nav"] = nav.copy()
    nav.attrs["daily_total_return"] = nav.copy()
    nav.attrs["monthly_total_return"] = nav.copy()
    nav.attrs["return_quality"] = {
        "A": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
        "B": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
    }

    captured: dict[str, float] = {}

    def spy_simulate(*args, **kwargs):
        captured["monthly_investment"] = kwargs["monthly_investment"]
        captured["initial_lump_sum"] = kwargs["initial_lump_sum"]
        return []

    monkeypatch.setattr(
        "api.routes.get_fund_data", lambda *a, **k: (nav, {"A": "A", "B": "B"}, [])
    )
    monkeypatch.setattr("api.routes.simulate_strategy_frontier", spy_simulate)

    response = client.post(
        "/api/analyze",
        json={
            "fund_codes": ["A", "B"],
            "fund_fees": {},
            "include_strategy_frontier": True,
            "initial_lump_sum": 0.0,
            "monthly_investment": 0.0,
        },
    )
    assert response.status_code == 200
    assert captured["monthly_investment"] == pytest.approx(0.0)
    assert captured["initial_lump_sum"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Deterministic Manual Verification Snapshots A, B1, B2, C via API
# ---------------------------------------------------------------------------


def _mock_constant_nav(codes: list[str], *, with_rf: bool = False) -> pd.DataFrame:
    dates = pd.date_range("2026-01-31", periods=4, freq="ME")
    data = {code: [1.0] * len(dates) for code in codes}
    if with_rf:
        data["RiskFree"] = [1.0] * len(dates)
    df = pd.DataFrame(data, index=dates)
    df.attrs["daily_nav"] = df.copy()
    df.attrs["daily_total_return"] = df.copy()
    df.attrs["monthly_total_return"] = df.copy()
    df.attrs["corporate_actions"] = ()
    df.attrs["return_quality"] = {
        code: ReturnQuality(status="verified", corporate_action_coverage_complete=True)
        for code in df.columns
    }
    return df


def test_deterministic_api_snapshot_a_exit_with_new_money_and_rf_limit(monkeypatch):
    """Snapshot A: exit A=1000, new=100, target A/B/RF=0/0.5/0.5, RF limit=0."""
    nav = _mock_constant_nav(["A", "B"], with_rf=True)
    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (
            nav.copy(),
            {"A": "Fund A", "B": "Fund B", "RiskFree": "RF"},
            [],
        ),
    )

    response = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "B"],
            "weights": {"A": 0.0, "B": 0.5, "RiskFree": 0.5},
            "current_holdings": {"A": 1000.0, "B": 0.0, "RiskFree": 0.0},
            "current_cash": 0.0,
            "monthly_budget": 100.0,
            "exit_fund_codes": ["A"],
            "fund_investment_limits": {"RiskFree": {"monthly_limit": 0.0}},
            "risk_free_rate": 0.0,
            "rebalance_enabled": False,
        },
    )
    assert response.status_code == 200
    body = response.json()
    advice = {row["code"]: row for row in body["fund_advice"]}
    assert advice["A"]["action"] == "Sell"
    assert advice["A"]["amount"] == pytest.approx(1000.0)
    assert advice["B"]["action"] == "Buy"
    assert advice["B"]["amount"] == pytest.approx(100.0)
    assert advice["PendingCash"]["executable_holding"] == pytest.approx(1000.0)
    assert advice["Cash"]["executable_holding"] == pytest.approx(0.0)


def test_deterministic_api_snapshot_b1_and_b2_rebalance_step_and_min_purchase(
    monkeypatch,
):
    """Snapshots B1 (step=1 -> sell 500, cond buy 500) & B2 (min=100 -> sell 0, buy 100)."""
    nav = _mock_constant_nav(["A", "B"])
    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"A": "Fund A", "B": "Fund B"}, []),
    )

    resp_b1 = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "B"],
            "weights": {"A": 0.5, "B": 0.5},
            "current_holdings": {"A": 1001.0, "B": 0.0},
            "current_cash": 0.0,
            "monthly_budget": 0.0,
            "amount_step": 1.0,
            "rebalance_enabled": True,
        },
    )
    assert resp_b1.status_code == 200
    body_b1 = resp_b1.json()
    advice_b1 = {row["code"]: row for row in body_b1["fund_advice"]}
    assert advice_b1["A"]["action"] == "Sell"
    assert advice_b1["A"]["amount"] == pytest.approx(500.0)
    assert advice_b1["PendingCash"]["executable_holding"] == pytest.approx(500.0)
    assert body_b1["rebalancing"]["conditional_buys_after_settlement"] == {
        "B": pytest.approx(500.0)
    }

    resp_b2 = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "B"],
            "weights": {"A": 0.5, "B": 0.5},
            "current_holdings": {"A": 200.0, "B": 0.0},
            "current_cash": 0.0,
            "monthly_budget": 100.0,
            "min_purchase_amount": 100.0,
            "rebalance_enabled": True,
        },
    )
    assert resp_b2.status_code == 200
    body_b2 = resp_b2.json()
    advice_b2 = {row["code"]: row for row in body_b2["fund_advice"]}
    assert advice_b2["A"]["action"] == "Hold"
    assert advice_b2["A"]["amount"] == pytest.approx(0.0)
    assert advice_b2["B"]["action"] == "Buy"
    assert advice_b2["B"]["amount"] == pytest.approx(100.0)
    assert "PendingCash" not in advice_b2


def test_deterministic_api_snapshot_c_rejects_bool_422_and_unknown_holding_400(
    monkeypatch,
):
    """Snapshot C: raw bool -> HTTP 422; out-of-universe holding -> HTTP 400."""
    nav = _mock_constant_nav(["A"])
    monkeypatch.setattr(
        "api.routes.get_fund_data", lambda *a, **k: (nav.copy(), {"A": "Fund A"}, [])
    )

    resp_bool = client.post(
        "/api/backtest_strategies",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 1.0},
            "fund_fees": {},
            "start_date": "2026-01-01",
            "end_date": "2026-04-30",
            "monthly_investment": 100.0,
            "initial_holdings": {"A": True},
        },
    )
    assert resp_bool.status_code == 422

    resp_unknown = client.post(
        "/api/backtest_strategies",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 1.0},
            "fund_fees": {},
            "start_date": "2026-01-01",
            "end_date": "2026-04-30",
            "monthly_investment": 100.0,
            "initial_holdings": {"A": 100.0, "UNKNOWN": 500.0},
        },
    )
    assert resp_unknown.status_code == 400
    assert "UNKNOWN" in resp_unknown.json()["detail"]
