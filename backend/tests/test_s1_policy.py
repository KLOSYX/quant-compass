import numpy as np
import pandas as pd
import pytest
from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month

RF = "RiskFree"


def run(h, weights=None, cash=0, history=None, **changes):
    target = weights or {"A": 0.5, "B": 0.5}
    params = dict(monthly_budget=0, carry_confirmed=True, risk_free_rate=0)
    return plan_month(
        columns=list(target),
        state=PortfolioState(h, cash),
        strategy=StrategySpec("fixed", target),
        context=ExecutionContext(**(params | changes)),
        as_of=pd.Timestamp("2026-12-01"),
        monthly_returns=history,
    )


def sample(**series):
    return pd.DataFrame(
        series, index=pd.date_range("2023-12-01", periods=36, freq="MS")
    )


def test_authorization():
    for block, b, rf in [(False, 18000, 2000), (True, 0, 4000)]:
        z = run(
            {"A": 50000, "B": 30000, RF: 20000},
            {"A": 0.4, "B": 0.4, RF: 0.2},
            monthly_budget=20000,
            investment_limits={"B": {"monthly_limit": 0}} if block else {},
        )
        assert (z.total_gross_buy, z.risk_free_gross_buy, z.cash_after) == (
            b,
            rf,
            20000 - b - rf,
        )
    z = run({"A": 0, RF: 0}, {"A": 0, RF: 1}, cash=50000, carry_cash=50000)
    assert z.cash_after == 50000 and not z.risk_free_gross_buy


def test_fee_repair():
    for cap, gross in [(50000, 20100.51), (10000, 10000)]:
        z = run(
            {"A": 50000, "B": 0},
            cash=10000,
            minimum_cash_reserve=30000,
            sell_fees={"A": 0.005},
            redemption_limits={"A": cap},
        )
        assert z.total_gross_sell == gross
        assert z.cash_reserve_shortfall == 20000
        assert z.cash_after == 10000 and z.pending_sale_proceeds == min(
            20000.01, cap * 0.995
        )
    z = run(
        {"A": 60000, RF: 40000},
        {"A": 0.6, RF: 0.4},
        cash=10000,
        minimum_cash_reserve=30000,
    )
    assert z.risk_free_gross_sell == z.pending_sale_proceeds == 20000
    assert z.total_gross_sell == 20000 and z.cash_after == 10000


def test_risk_only_and_no_repeat():
    h = sample(A=np.arange(36) / 1000, B=0)
    for mode, sold in [("to_target", 25000), ("to_band", 23900)]:
        for blocked in [False, True]:
            z = run(
                {"A": 80000, "B": 20000},
                history=h,
                monthly_budget=10000,
                rebalance_trim_mode=mode,
                investment_limits={"B": {"monthly_limit": 0}} if blocked else {},
            )
            assert z.total_gross_sell == z.pending_sale_proceeds == sold
            assert z.total_gross_buy == (0 if blocked else 10000)
    for _ in range(3):
        z = run({"A": 56100, "B": 30000}, history=h, cash=23900, carry_cash=23900)
        assert z.total_gross_sell == 0 and z.cash_after == 23900


def test_first_attainment():
    h = sample(A=[0.01, -0.01] * 18, B=[0.01, 0.01, -0.01, -0.01] * 9)
    z = run(
        {"A": 60000, "B": 25000, RF: 15000}, {"A": 0.4, "B": 0.4, RF: 0.2}, history=h
    )
    assert z.total_gross_sell == 9255.55


def test_advisory_only():
    h = sample(A=0, B=[0.008, 0.012] * 18)
    z = run({"A": 80000, "B": 20000}, history=h)
    a = z.allocation_diagnostics["return_adjustment_advisory"]
    assert a["historical_gap"] == pytest.approx(0.036)
    assert a["gross_sell"] == 29000
    assert a["mean_gain"] == pytest.approx(3356.31, abs=0.005)
    assert a["lower_bound"] == pytest.approx(3351.48, abs=0.005)
    assert z.total_gross_sell == z.pending_sale_proceeds == z.transaction_fees == 0
    for extra in [
        dict(estimation_window=34),
        dict(investment_limits={"B": {"monthly_limit": 0}}),
        dict(carry_confirmed=False),
    ]:
        z = run({"A": 80000, "B": 20000}, history=h, **extra)
        assert not z.allocation_diagnostics["return_adjustment_advisory"].get(
            "gross_sell"
        )
    z = run(
        {"A": 80000, "B": 20000},
        history=h,
        amount_step=1000,
        min_purchase_amount=1000,
        sell_fees={"A": 0.005},
    )
    assert (
        z.allocation_diagnostics["return_adjustment_advisory"]["gross_sell"] == 28140.70
    )


def test_prior_cash_is_neither_new_budget_nor_reusable_receivables():
    account = {"A": 80000, "B": 20000}
    for amount in (1, 3000):
        with pytest.raises(ValueError, match="carry_cash"):
            run(
                account,
                cash=10000,
                available_existing_cash=8000,
                minimum_cash_reserve=2000,
                carry_cash=amount,
            )
    z = run(
        account,
        cash=5000,
        monthly_budget=3000,
        available_existing_cash=1000,
        minimum_cash_reserve=2000,
        carry_cash=2000,
        pending_sale_proceeds=1500,
        pending_reserve_proceeds=500,
    )
    d = z.allocation_diagnostics
    assert (d["investment_capital"], d["authorized_budget"], z.total_gross_buy) == (
        107000,
        4000,
        4000,
    )
    assert (
        z.cash_after,
        d["pending_investment_proceeds"],
        d["pending_reserve_proceeds"],
    ) == (4000, 1000, 500)
    assert z.total_gross_sell == 0
    z = run(account, cash=5000, carry_cash=5000, carry_confirmed=False)
    assert z.allocation_diagnostics["investment_capital"] == 100000
    assert (
        z.allocation_diagnostics["risk_sale_analysis"]["status"] == "carry_unconfirmed"
    )


def test_mixed_legacy_keys_and_reuse_rejected_even_for_zero():
    from pydantic import ValidationError
    from api.models import CurrentRecommendationRequest
    from core.monthly_cash import policy_inputs

    req = dict(
        monthly_budget=0, fund_codes=["A"], weights={"A": 1}, pending_sale_proceeds=125
    )
    for conflict in [
        dict(pending_investment_proceeds=0),
        dict(pending_reserve_proceeds=0),
        dict(reuse_settled_sale_proceeds=True),
    ]:
        with pytest.raises(ValidationError):
            CurrentRecommendationRequest(**req, **conflict)
    assert (
        policy_inputs(CurrentRecommendationRequest(**req))["pending_reserve_proceeds"]
        == 125
    )


def test_history_cutoff_and_advisory_outage_cannot_change_risk_order(monkeypatch):
    h = sample(A=[0.02, -0.02] * 18, B=0)
    h.loc["2026-12-01"] = [-0.8, 0.9]
    for n in [23, 24]:
        z = run({"A": 80000, "B": 20000}, history=h.iloc[-n - 1 :])
        assert z.total_gross_sell == (29000 if n == 24 else 0)
        assert z.allocation_diagnostics["risk_sale_analysis"]["observations"] == n
    h.iloc[-18, 0] = np.nan
    assert not run({"A": 80000, "B": 20000}, history=h).total_gross_sell

    def unavailable(*args):
        raise ArithmeticError("unavailable")

    monkeypatch.setattr("core.return_advisory.evaluate_adjustment", unavailable)
    z = run({"A": 80000, "B": 20000}, history=h.fillna(0))
    assert z.total_gross_sell == 29000
    assert (
        z.allocation_diagnostics["return_adjustment_advisory"]["status"]
        == "solver_fallback"
    )


def test_shared_redemption_cap_and_negative_correlation_minimum():
    from core.rebalancing import choose_sales

    ctx = ExecutionContext(monthly_budget=0, redemption_limits={"A": 1200})
    orders = choose_sales(
        ["A", "S"],
        np.array([8000.0, 6000.0]),
        np.eye(2),
        14000,
        0,
        {"S": "A"},
        {"A": 3000},
        ctx,
    )
    assert sum(orders.values()) == 3000 and orders.get("A", 0) <= 1200
    orders = choose_sales(
        ["B", "S"],
        np.array([6000.0, 4000.0]),
        np.array([[1.0, -0.5], [-0.5, 1.0]]),
        10000,
        0,
        {},
        {"B": 6000},
        ctx,
    )
    assert orders == {"B": 4000.0}


def test_frozen_pending_settles_once_and_never_inflates_backtest_nav():
    from core.backtest import backtest_fixed_target

    nav = pd.DataFrame(
        {"A": [1.0, 1.0, 1.0]}, index=pd.date_range("2026-01-31", periods=3, freq="ME")
    )
    for authorize in (True, False):
        book = backtest_fixed_target(
            nav,
            {"A": 1.0},
            0,
            initial_holdings={"A": 1000},
            initial_cash=100,
            minimum_cash_reserve=300,
            simulation=dict(
                carry_confirmed=True,
                pending_sale_proceeds=600,
                pending_reserve_proceeds=100,
                authorize_next=authorize,
            ),
        )
        assert book["final_value"] == 1700 and book["final_unit_nav"] == pytest.approx(
            1
        )
        jan, feb, mar = book["attribution"].values()
        assert jan["PendingCash"] == 600 and jan["Cash"] == 100
        assert feb["Cash"] == mar["Cash"] == (300 if authorize else 700)
        assert feb["A"] == mar["A"] == (1400 if authorize else 1000)


def test_simulation_pending_order_expires_without_fill_and_invalid_carry_is_rejected():
    from core.backtest import backtest_fixed_target

    nav = pd.DataFrame(
        {"A": [1.0, 0.4]}, index=pd.date_range("2026-01-31", periods=2, freq="ME")
    )
    kwargs = dict(
        df_nav=nav,
        weights_dict={"A": 1.0},
        monthly_investment=100,
        initial_holdings={"A": 10000},
        initial_cash=1000,
    )
    with pytest.raises(ValueError, match="carry_cash"):
        backtest_fixed_target(
            **kwargs, simulation=dict(carry_cash=999999, carry_confirmed=False)
        )
    z = backtest_fixed_target(
        **kwargs,
        simulation=dict(carry_confirmed=True, pending_sell_amounts={"A": 5000}),
    )
    jan, feb = z["execution"].values()
    assert jan["total_gross_buy"] == jan["total_gross_sell"] == 0
    assert feb["total_gross_buy"] == 200 and feb["pending_sale_proceeds"] == 0
    assert z["final_value"] == 5200


def test_legacy_shadow_pending_is_repair_and_raw_is_immutable():
    from core.decision_replay import _execution_context
    from dataclasses import asdict
    import json

    raw = json.loads(
        json.dumps(
            asdict(ExecutionContext(monthly_budget=0, pending_sale_proceeds=10000))
        )
    )
    for field in [
        "pending_reserve_proceeds",
        "carry_confirmed",
        "carry_cash",
        "estimation_window",
        "risk_free_rate",
    ]:
        raw.pop(field)
    ctx = _execution_context(raw, ("A", "B"))
    assert (
        ctx.pending_reserve_proceeds == 10000 and "pending_reserve_proceeds" not in raw
    )
    z = run(
        {"A": 80000, "B": 20000},
        pending_sale_proceeds=10000,
        pending_reserve_proceeds=ctx.pending_reserve_proceeds,
    )
    assert z.total_net_sell_proceeds == 0 and z.pending_sale_proceeds == 10000
    assert z.allocation_diagnostics["investment_capital"] == 100000


@pytest.mark.parametrize(
    "priority", [dict(rebalance_enabled=False), dict(pending_sell_amounts={"A": 100})]
)
def test_unconfirmed_carry_warning_independent_of_sell_priority(priority):
    z = run(
        {"A": 56100, "B": 30000},
        cash=23900,
        monthly_budget=10000,
        carry_cash=23900,
        carry_confirmed=False,
        **priority,
    )
    assert z.allocation_diagnostics["investment_capital"] == 96100
    assert z.allocation_diagnostics["carry_warning"] == "carry_unconfirmed"
    assert z.total_gross_sell == 0


def test_reverse_deletion_removes_a_previously_useful_sale():
    from core.rebalancing import choose_sales

    # Two factors plus independent residuals. E reduces variance after D and F, but
    # later sales change its marginal risk and make the E order redundant.
    codes = list("ABCDEF")
    exposures = np.array([[-1, -3], [4, 2], [2, 1], [-3, 1], [2, -1], [0, 4]])
    empirical = exposures @ exposures.T
    cov = 0.8 * empirical + 0.2 * np.diag(np.diag(empirical))
    assets = np.array([700.0, 100.0, 300.0, 700.0, 500.0, 500.0])
    limits = dict(zip(codes, [420, 90, 60, 350, 200, 50]))
    orders = choose_sales(
        codes, assets, cov, 2800.0, 0.0, {}, limits, ExecutionContext(monthly_budget=0)
    )
    assert orders == {"D": 350.0, "F": 50.0, "A": 94.24, "B": 60.42, "C": 44.16}

    def variance(sales):
        remaining = assets - np.array([sales.get(c, 0.0) for c in codes])
        factors = remaining @ exposures
        return 0.8 * (factors @ factors) + 0.2 * ((remaining**2) @ np.diag(empirical))

    prefix = {"D": 350, "F": 50}
    assert variance({**prefix, "E": 172}) < variance(prefix)
    assert variance(orders) < variance({**orders, "E": 172})
    for code in orders:
        assert variance(orders) < variance({**orders, code: 0})
