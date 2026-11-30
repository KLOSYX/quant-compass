"""Check posted and recommended amounts at the same instant and unit prices."""

import pandas as pd
from core.backtest import backtest_fixed_target
from core.decision import ExecutionContext, PortfolioState
from tests.test_financial_invariants_property import (
    AS_OF,
    CODES,
    advice_by_code,
    online_request,
    recommend,
)


def first_month(holdings, budget, reserve):
    state = PortfolioState(dict(zip(CODES, holdings)), cash=0.0)
    weights = dict.fromkeys(CODES, 1 / 3)
    fees = dict.fromkeys(CODES, 0.0)
    context = ExecutionContext(
        monthly_budget=budget,
        buy_fees=fees,
        sell_fees=fees,
        minimum_cash_reserve=reserve,
        planned_purchase_days=1,
    )
    market = pd.DataFrame(1.0, columns=CODES, index=[AS_OF])
    online, (timestamp, plan) = recommend(
        online_request(state, weights, context), market
    )
    replay = backtest_fixed_target(
        market.set_axis([timestamp]),
        weights,
        budget,
        initial_holdings=state.holdings,
        initial_cash=state.cash,
        buy_fee=fees,
        sell_fee=fees,
        minimum_cash_reserve=reserve,
        planned_purchase_days=1,
    )
    period = timestamp.strftime("%Y-%m")
    return online, plan, replay["execution"][period], replay["attribution"][period]


def test_reserve_sales_stay_pending_in_full_across_three_assets():
    online, plan, execution, holdings = first_month((0.01, 0.01, 2.0), 0.0, 2.02)
    assert online["pending_sale_proceeds"] == execution["pending_sale_proceeds"] == 2.02
    assert plan.reserve_repair_pending_proceeds == holdings["PendingCash"] == 2.02
    assert plan.cash_after == execution["cash_after"] == holdings["Cash"] == 0.0
    assert (
        plan.reused_sale_proceeds
        == execution["pending_distribution_receivables"]
        == 0.0
    )


def test_full_reserve_sale_posts_zero_position_and_all_proceeds():
    online, plan, execution, holdings = first_month((0.0, 0.01, 0.0), 2.0, 2.01)
    row = advice_by_code(online)["B"]
    sale = execution["funds"]["B"]
    assert (
        row["executable_holding"] == sale["executable_holding"] == holdings["B"] == 0.0
    )
    assert row["amount"] == sale["gross_sell"] == sale["current_holding"] == 0.01
    assert (
        row["net_sale_proceeds"]
        == sale["net_sell_proceeds"]
        == holdings["PendingCash"]
        == 0.01
    )
    assert holdings["Cash"] == 2.0
    assert plan.transaction_fees == 0.0


def test_partial_reserve_sale_preserves_real_subcent_holding():
    online, _, execution, holdings = first_month((0.0, 0.01, 0.0), 2.0, 2.00999)
    row = advice_by_code(online)["B"]
    sale = execution["funds"]["B"]
    assert row["executable_holding"] == sale["executable_holding"] == holdings["B"]
    assert 0 < holdings["B"] == sale["current_holding"] - sale["gross_sell"] < 0.01
