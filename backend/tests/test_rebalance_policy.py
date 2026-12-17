"""Independent monetary examples for the single fixed-target execution path."""

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from core.backtest import backtest_fixed_target
from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month
from core.errors import InvalidInputError
from core.portfolio import decompose_selected_weights
from core.risk import estimate_account_risk


def history(codes, risky="A"):
    frame = pd.DataFrame(
        0.0, columns=codes, index=pd.date_range("2022-01-01", periods=60, freq="MS")
    )
    frame[risky] = [0.05, -0.05] * 30
    return frame


def plan(holdings=None, cash=0, weights=None, risky="A", **settings):
    weights = weights or {"A": 0.5, "B": 0.5}
    return plan_month(
        columns=list(weights),
        state=PortfolioState(holdings or {"A": 70000, "B": 30000}, cash),
        strategy=StrategySpec("confirmed", weights),
        context=ExecutionContext(
            **{"monthly_budget": 10000, "carry_confirmed": True, **settings}
        ),
        as_of="2026-09-19",
        monthly_returns=history(weights, risky),
    )


def test_new_money_first_then_risk_sale_without_conditional_purchase():
    result = plan()
    assert result.funds["B"].gross_buy == 10000
    assert result.funds["A"].gross_sell == pytest.approx(13900, abs=0.01)
    assert result.pending_sale_proceeds == pytest.approx(13900, abs=0.01)
    assert result.cash_after == 0
    assert (
        result.allocation_diagnostics["rebalancing"][
            "conditional_buys_after_settlement"
        ]
        == {}
    )


def test_contributions_sufficient_to_restore_target_require_no_sales():
    result = plan(holdings={"A": 60000, "B": 40000}, monthly_budget=20000)
    assert result.total_gross_sell == 0
    assert result.funds["B"].executable_holding == 60000


@pytest.mark.parametrize("cap,sale", [(0, 13900), (10000, 13900), (12000, 13900)])
def test_sales_independent_of_receiving_capacity(cap, sale):
    result = plan(investment_limits={"B": {"monthly_limit": cap}})
    assert result.total_gross_sell == pytest.approx(sale, abs=0.01)
    assert result.funds["B"].gross_buy <= cap


def test_purchase_minimum_does_not_veto_risk_sale():
    result = plan(monthly_budget=0, min_purchase_amount=50000)
    assert result.total_gross_sell == 19000


@pytest.mark.parametrize("buy_fee", [0, 0.01])
def test_blocked_target_preserves_partial_rebalance_without_overbuying(buy_fee):
    result = plan(
        holdings={"A": 100000, "B": 0, "C": 0},
        weights={"A": 0.2, "B": 0.3, "C": 0.5},
        monthly_budget=10000,
        cash=5000,
        minimum_cash_reserve=5000,
        investment_limits={"C": {"monthly_limit": 0}},
        buy_fees={"B": buy_fee},
    )
    diagnostic = result.allocation_diagnostics["rebalancing"]
    conditional = diagnostic["conditional_buys_after_settlement"]
    assert diagnostic["status"] == "rebalance_planned"
    assert result.funds["A"].gross_sell >= 23000 - 0.01
    assert result.funds["C"].gross_buy == 0
    assert result.funds["B"].gross_buy == 10000
    assert result.cash_after == 5000
    assert result.pending_sale_proceeds == pytest.approx(result.total_gross_sell)
    assert conditional == {}
    assert result.funds["B"].executable_holding <= 33000
    assert (
        sum(f.executable_holding for f in result.funds.values())
        + result.cash_after
        + result.pending_sale_proceeds
        + result.transaction_fees
    ) == pytest.approx(115000)


def test_high_sale_fee_is_accounted_for_but_does_not_veto_restoration():
    result = plan(sell_fees={"A": 0.02})
    assert result.total_gross_sell == pytest.approx(13900, abs=0.02)
    assert result.transaction_fees == pytest.approx(result.total_gross_sell * 0.02)
    assert (
        sum(f.executable_holding for f in result.funds.values())
        + result.cash_after
        + result.pending_sale_proceeds
        + result.transaction_fees
        == pytest.approx(110000)
    )


@pytest.mark.parametrize(
    "extra", [{"pending_sale_proceeds": 15000}, {"pending_sell_amounts": {"A": 15000}}]
)
def test_pending_orders_prevent_repeated_discretionary_sale(extra):
    result = plan(**extra)
    assert result.total_gross_sell == 0
    assert (
        result.allocation_diagnostics["rebalancing"]["status"]
        == "awaiting_existing_orders"
    )


def test_pending_redemption_prevents_opposite_purchase():
    result = plan(holdings={"A": 10000, "B": 90000}, pending_sell_amounts={"A": 1000})
    assert result.funds["A"].gross_buy == 0


def test_pending_cash_does_not_cover_today_reserve_or_repeat_repair():
    result = plan(
        holdings={"A": 1000, "B": 0},
        monthly_budget=0,
        minimum_cash_reserve=500,
        pending_sale_proceeds=500,
    )
    assert result.total_gross_sell == 0
    assert result.cash_reserve_shortfall == 500
    assert result.total_gross_buy == 0


def test_redemption_limit_and_submitted_amount_are_respected():
    result = plan(redemption_limits={"A": 100})
    assert result.total_gross_sell == pytest.approx(100, abs=0.01)
    with pytest.raises(ValueError, match="exceeds current holding"):
        plan(pending_sell_amounts={"A": 70001})


def test_only_explicitly_authorized_cash_can_be_invested():
    held = {"A": 50000, "B": 50000}
    locked = plan(
        holdings=held, cash=20000, monthly_budget=0, minimum_cash_reserve=5000
    )
    assert locked.cash_after == 20000
    allowed = plan(
        holdings=held,
        cash=20000,
        monthly_budget=0,
        minimum_cash_reserve=5000,
        available_existing_cash=15000,
    )
    assert allowed.cash_after == 5000
    assert allowed.total_gross_buy == 15000
    with pytest.raises(ValueError, match="cannot exceed"):
        plan(cash=100, available_existing_cash=101)


def test_small_deviation_does_not_trigger_sale_and_large_confirmed_change_does():
    held = {"A": 50000, "B": 50000}
    small = plan(holdings=held, monthly_budget=0, weights={"A": 0.51, "B": 0.49})
    assert small.total_gross_sell == 0
    large = plan(
        risky="B", holdings=held, monthly_budget=0, weights={"A": 0.7, "B": 0.3}
    )
    assert large.funds["B"].gross_sell == pytest.approx(19000, abs=0.01)


def test_solver_failure_retains_buy_plan():
    with patch(
        "core.rebalancing.estimate_covariance", side_effect=RuntimeError("unavailable")
    ):
        result = plan()
    assert result.funds["B"].gross_buy == 10000
    assert result.total_gross_sell == 0
    assert result.allocation_diagnostics["rebalancing"]["status"] == "solver_fallback"


@pytest.mark.parametrize(
    ("weights", "error"),
    [
        ({"A": 0.6, "B": 0.2}, InvalidInputError),
        ({"A": 1.2, "B": -0.2}, InvalidInputError),
        ({"A": 1, "outside": 0}, InvalidInputError),
        ({"A": float("nan")}, ValueError),
    ],
)
def test_invalid_complete_weights_are_rejected_without_normalization(weights, error):
    with pytest.raises(error):
        decompose_selected_weights(weights, ["A", "B"])


def test_purchase_dates_must_be_real_remaining_plan_dates():
    for dates in [("2026-09-18",), ("2026-10-19",), ("2026-09-21", "2026-09-21")]:
        with pytest.raises(ValueError, match="purchase dates"):
            plan(planned_purchase_dates=dates)
    result = plan(planned_purchase_dates=("2026-09-21", "2026-10-01"))
    assert len(result.allocation_diagnostics["purchase_dates"]) == 2


@pytest.mark.parametrize("authorize", [False, True])
def test_settled_rebalance_proceeds_require_next_period_authorization(authorize):
    prices = pd.DataFrame(
        {"A": [1, 1, 1], "B": [1, 1, 1]},
        index=pd.date_range("2026-01-31", periods=3, freq="ME"),
    )
    result = backtest_fixed_target(
        prices,
        {"A": 0.5, "B": 0.5},
        0,
        initial_holdings={"A": 70000, "B": 30000},
        simulation={"carry_confirmed": True, "authorize_next": authorize},
        estimation_nav=(1 + history(prices.columns)).cumprod(),
    )
    assert result["attribution"]["2026-01"]["PendingCash"] == pytest.approx(
        19000, abs=0.01
    )
    assert result["attribution"]["2026-02"]["A"] == pytest.approx(51000, abs=0.01)
    assert result["attribution"]["2026-02"]["B"] == pytest.approx(
        49000 if authorize else 30000, abs=0.01
    )
    assert result["execution"]["2026-02"]["total_gross_sell"] == 0


def test_risk_uses_actual_cash_dilution_and_missing_returns_are_not_zero():
    values = [1.0] * 80 + [0.5] * 80
    nav = pd.DataFrame(
        {"A": values}, index=pd.bdate_range("2025-01-01", periods=len(values))
    )
    whole = estimate_account_risk(nav, {"A": 1000}, 1000)
    half = estimate_account_risk(nav, {"A": 500}, 1000)
    assert whole["max_drawdown"] == pytest.approx(0.5)
    assert half["max_drawdown"] == pytest.approx(0.25)
    assert estimate_account_risk(nav, {"B": 500}, 1000)["cvar_loss"] is None


def test_randomized_cash_fee_limit_and_holdings_conservation():
    rng = np.random.default_rng(20260920)
    for _ in range(100):
        holdings = dict(zip(["A", "B"], rng.uniform(0, 10000, 2)))
        cash, budget, reserve = rng.uniform(0, 1000, 3)
        cap = float(rng.choice([0, 100, 500, 5000]))
        result = plan(
            holdings=holdings,
            cash=cash,
            monthly_budget=budget,
            minimum_cash_reserve=reserve,
            buy_fees={"A": 0.015, "B": 0.002},
            sell_fees={"A": 0.02, "B": 0.01},
            investment_limits={c: {"monthly_limit": cap} for c in holdings},
        )
        assert result.cash_after >= min(cash + budget, reserve) - 1e-6
        assert sum(holdings.values()) + cash + budget == pytest.approx(
            sum(f.executable_holding for f in result.funds.values())
            + result.cash_after
            + result.pending_sale_proceeds
            + result.transaction_fees
        )
        for c, f in result.funds.items():
            assert 0 <= f.gross_sell <= holdings[c]
            assert f.gross_buy <= cap + 1e-6
            assert not (f.gross_sell > 0 and f.gross_buy > 0)


def test_solver_exception_preserves_new_money_plan():
    with patch(
        "core.rebalancing.choose_sales", side_effect=ValueError("solver unavailable")
    ):
        result = plan()
    assert result.total_gross_sell == 0
    assert result.funds["B"].gross_buy == 10000
    assert result.allocation_diagnostics["rebalancing"]["status"] == "solver_fallback"


def test_exact_trigger_boundary_does_not_sell_but_material_excess_does():
    edge = plan(holdings={"A": 52000, "B": 48000}, monthly_budget=0)
    assert edge.total_gross_sell == 0
    beyond = plan(holdings={"A": 52100, "B": 47900}, monthly_budget=0)
    assert beyond.total_gross_sell == pytest.approx(1100, abs=0.01)


def test_small_monthly_market_oscillations_do_not_create_round_trip_sales():
    nav = pd.DataFrame(
        {"A": [1.0, 1.01] * 12, "B": [1.0] * 24},
        index=pd.date_range("2024-01-31", periods=24, freq="ME"),
    )
    result = backtest_fixed_target(
        nav,
        {"A": 0.5, "B": 0.5},
        0,
        initial_holdings={"A": 50000, "B": 50000},
    )
    assert all(month["total_gross_sell"] == 0 for month in result["execution"].values())


def test_removed_modes_and_unknown_parameters_are_rejected():
    from pydantic import ValidationError
    from api.models import CurrentRecommendationRequest

    for retired in [{"strategy_mode": "retired_mode"}, {"retired_parameter": 0.5}]:
        with pytest.raises(ValidationError):
            CurrentRecommendationRequest(fund_codes=["A"], weights={"A": 1}, **retired)


@pytest.mark.parametrize(("mode", "sale"), [("to_band", 9500), ("to_target", 12000)])
def test_a2_only_breached_exposure_sells_and_backtest_matches(mode, sale):
    codes = ["A", "B", *(f"R{i}" for i in range(10))]
    weights = {"A": 0.15, "B": 0.15, **dict.fromkeys(codes[2:], 0.07)}
    holdings = {"A": 27000, "B": 16000, **dict.fromkeys(codes[2:], 5700)}
    common = dict(rebalance_band=0.05, rebalance_trim_mode=mode)
    result = plan(holdings=holdings, weights=weights, monthly_budget=0, **common)
    rebal = result.allocation_diagnostics["rebalancing"]
    assert rebal["trim_mode"] == mode and rebal["triggered_exposures"] == ["A"]
    assert result.funds["A"].gross_sell == pytest.approx(sale, abs=0.01)
    assert result.funds["B"].gross_sell == 0
    replay = backtest_fixed_target(
        pd.DataFrame(1.0, columns=codes, index=[pd.Timestamp("2026-09-30")]),
        weights,
        0,
        initial_holdings=holdings,
        simulation={"carry_confirmed": True},
        estimation_nav=(1 + history(codes)).cumprod(),
        **common,
    )
    trades = replay["execution"]["2026-09"]
    replayed = trades["allocation_diagnostics"]["rebalancing"].copy()
    for key in ("volatility_after", "volatility_before", "target_volatility"):
        assert replayed.pop(key) == pytest.approx(rebal.pop(key), abs=1e-14)
    assert replayed == rebal
    assert trades["total_gross_sell"] == result.total_gross_sell
    disabled = plan(
        holdings=holdings,
        weights=weights,
        monthly_budget=0,
        rebalance_enabled=False,
        **common,
    )
    assert disabled.total_gross_sell == 0
    assert (
        disabled.allocation_diagnostics["rebalancing"]["policy_decision"]
        == "policy_hold"
    )


def test_underweight_breach_alone_does_not_drag_any_overweight_fund_into_sales():
    result = plan(
        holdings={"A": 3600, "B": 3600, "C": 2800},
        monthly_budget=0,
        weights={"A": 0.33, "B": 0.33, "C": 0.34},
        rebalance_band=0.05,
    )
    diag = result.allocation_diagnostics["rebalancing"]
    assert diag["max_deviation_after_new_money"] == pytest.approx(0.06)
    assert (
        diag["policy_decision"] == "policy_hold" and diag["triggered_exposures"] == []
    )
    assert result.total_gross_sell == 0


@pytest.mark.parametrize(
    ("inputs", "decision", "status"),
    [
        ({"rebalance_enabled": False}, "policy_hold", "disabled"),
        (
            {"pending_sale_proceeds": 10},
            "deferred_by_priority",
            "awaiting_existing_orders",
        ),
        (
            {"carry_confirmed": False},
            "deferred_by_priority",
            "carry_unconfirmed",
        ),
    ],
)
def test_overweight_row_explains_decision(inputs, decision, status):
    from api.presentation import build_fund_advice

    result = plan(**inputs)
    diag = result.allocation_diagnostics
    assert diag["rebalancing"]["status"] == status
    assert diag["rebalancing"]["policy_decision"] == decision
    row = build_fund_advice(result, ["A"], {}, {}, {}, diag)[0]
    assert (
        row["reason_code"]
        == {
            "disabled": "hold_rebalance_disabled",
            "awaiting_existing_orders": "hold_awaiting_existing_orders",
            "carry_unconfirmed": "hold_carry_unconfirmed",
        }[status]
    )
    assert {
        "disabled": "关闭",
        "carry_unconfirmed": "尚未确认",
        "awaiting_existing_orders": "在途订单",
    }[status] in row["reason"]


def test_equity_decline_draws_new_money_into_fixed_target():
    result = plan(holdings={"A": 45000, "B": 50000}, monthly_budget=1000)
    assert result.funds["A"].gross_buy == pytest.approx(1000)
    assert result.funds["A"].gross_sell == 0


def test_invalid_trim_mode_is_rejected_at_model_boundary():
    from pydantic import ValidationError
    from api.models import CurrentRecommendationRequest

    with pytest.raises(ValidationError):
        CurrentRecommendationRequest(
            fund_codes=["A"], weights={"A": 1}, rebalance_trim_mode="invalid"
        )


def test_legacy_group_mode_is_an_input_alias():
    from api.models import StrategyBacktestRequest

    parsed = StrategyBacktestRequest(
        fund_codes=["A"],
        weights={"A": 1},
        fund_fees={},
        start_date="2025-01-01",
        end_date="2025-12-31",
        monthly_investment=100,
        group_rebalance_trim_mode="to_target",
    )
    assert parsed.rebalance_trim_mode == "to_target"
    assert "group_rebalance_trim_mode" not in parsed.model_dump()
