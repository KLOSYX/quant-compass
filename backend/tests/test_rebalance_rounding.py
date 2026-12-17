"""Money-lattice tests with independent cent and receiving-capacity oracles."""

from decimal import Decimal
from math import floor
import pandas as pd
import pytest
from hypothesis import given, settings, strategies as st

from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month
from core.rebalance_rounding import distribute_step_rounding_remainder
from core.monthly_cash import minimum_sale, net_sale


@given(st.integers(1, 1000000), st.integers(0, 900))
def test_minimum_funding_is_exact(cents, permille):
    fee = permille / 1000
    sale = minimum_sale(cents / 100, cents / 10 + 1, fee)
    assert net_sale(sale, fee) == cents / 100
    assert net_sale(sale - 0.01, fee) < cents / 100


@settings(derandomize=True, max_examples=60, deadline=None)
@given(cents=st.integers(100, 100000), n=st.integers(2, 20))
def test_largest_remainders_consume_whole_units_and_respect_caps(cents, n):
    # Each gross quota is cents/n, each uncapped recipient can take ceil(cents/n).
    codes = [str(i) for i in range(n)]
    budget = cents / 100
    proposed = dict.fromkeys(codes, budget / n)
    caps = dict.fromkeys(codes, (cents // n + 1) / 100)
    caps[codes[0]] = (cents // n) / 100
    buys = distribute_step_rounding_remainder(
        proposed,
        executable=lambda c, x: min(caps[c], floor(round(x * 100, 8)) / 100),
        max_cash_to_spend=budget,
        aggregate_net_gap=budget,
        fees=dict.fromkeys(codes, 0),
        group_gap=lambda c, plan: budget - plan[c],
        substitute_for={},
        amount_step=0.01,
        min_purchase_amount=0,
    )
    assert sum(round(v * 100) for v in buys.values()) == cents
    assert all(
        v <= caps[c] and Decimal(str(v)) % Decimal(".01") == 0 for c, v in buys.items()
    )


@pytest.mark.parametrize("receivers", [10, 11, 12])
@pytest.mark.parametrize("step", [0.01, 1, 10])
def test_many_receivers_never_absorb_pending_cash(receivers, step):
    codes = [f"R{i}" for i in range(receivers)]
    weights = {"seller": 0.21, **dict.fromkeys(codes, 0.79 / receivers)}
    result = plan_month(
        columns=list(weights),
        state=PortfolioState({"seller": 100003.71}, cash=600),
        strategy=StrategySpec("fixed", weights),
        context=ExecutionContext(
            monthly_budget=137.21,
            carry_confirmed=True,
            minimum_cash_reserve=600,
            amount_step=step,
            min_purchase_amount=1,
            buy_fees={c: 0.001 + 0.0001 * i for i, c in enumerate(codes)},
            sell_fees={"seller": 0.007},
            investment_limits={codes[0]: {"monthly_limit": 100}},
        ),
        as_of=pd.Timestamp("2026-11-30"),
        monthly_returns=pd.DataFrame(
            {**dict.fromkeys(codes, 0.0), "seller": [0.01, -0.01] * 12},
            index=pd.date_range("2024-11-01", periods=24, freq="MS"),
        ),
    )
    diagnostics = result.allocation_diagnostics["rebalancing"]
    assert (
        diagnostics["policy_decision"] == diagnostics["status"] == "rebalance_planned"
    )
    assert diagnostics["triggered_exposures"] == ["seller"]
    assert result.total_gross_sell > 10000 and abs(result.accounting_error) < 1e-6
    pending = result.pending_sale_proceeds
    assert pending == pytest.approx(result.total_gross_sell * 0.993)
    orders = diagnostics["conditional_buys_after_settlement"]
    assert not orders and result.reused_sale_proceeds == 0
    assert result.total_gross_buy <= 137.21
    assert all(
        Decimal(str(v.gross_buy)) % Decimal(str(step)) == 0
        for v in result.funds.values()
    )
    assert result.cash_after >= 600 - 1e-7
