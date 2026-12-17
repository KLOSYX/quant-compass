"""Offline, shrinkable checks for the P2 financial invariants."""

import asyncio
from contextlib import nullcontext
from dataclasses import replace
from decimal import ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_UP, Decimal
from unittest.mock import Mock, patch

import pandas as pd
import pytest
from api import routes
from api.models import CurrentRecommendationRequest
from core import backtest
from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month
from core.domain import ReturnQuality
from hypothesis import example, given, settings
from hypothesis import strategies as st

PROPERTY = settings(derandomize=True, deadline=None, max_examples=40)
AS_OF = pd.Timestamp("2025-06-30")
CODES = ("A", "B", "RiskFree")
MONEY_TOLERANCE = 1e-6
MONEY = st.integers(0, 300_000).map(lambda cents: cents / 100)
FEE = st.integers(0, 300).map(lambda bps: bps / 10_000)


@st.composite
def investment_limit(draw):
    daily = draw(st.integers(0, 250))
    monthly = draw(st.integers(0, 2_000))
    return {
        "daily_limit": daily,
        "daily_used": draw(st.integers(0, daily)),
        "monthly_limit": monthly,
        "monthly_used": draw(st.integers(0, monthly)),
        "limit_basis": draw(st.sampled_from(["gross_cash_out", "net_asset_add"])),
    }


@st.composite
def funded_account(draw):
    parts = [draw(st.integers(1, 9)) for _ in CODES]
    weights = {code: part / sum(parts) for code, part in zip(CODES, parts)}
    state = PortfolioState({code: draw(MONEY) for code in CODES}, cash=draw(MONEY))
    context = ExecutionContext(
        monthly_budget=draw(MONEY),
        rebalance_trim_mode=draw(st.sampled_from(["to_band", "to_target"])),
        buy_fees={code: draw(FEE) for code in CODES},
        sell_fees={code: draw(FEE) for code in CODES},
        investment_limits=draw(
            st.dictionaries(st.sampled_from(CODES), investment_limit())
        ),
        minimum_cash_reserve=draw(MONEY),
        available_existing_cash=draw(st.sampled_from([0, state.cash / 2, state.cash])),
        planned_purchase_days=draw(st.integers(1, 21)),
        min_purchase_amount=draw(st.sampled_from([0, 1, 10, 100])),
        amount_step=draw(st.sampled_from([0.01, 0.1, 1, 5])),
    )
    return state, weights, context


def monthly_plan(state, weights, context):
    return plan_month(
        columns=CODES,
        state=state,
        strategy=StrategySpec("fixed-weight", weights),
        context=context,
        as_of=AS_OF,
    )


def online_request(state, weights, context):
    return CurrentRecommendationRequest(
        fund_codes=[code for code in weights if code != "RiskFree"],
        current_holdings=state.holdings,
        current_cash=state.cash,
        weights=weights,
        monthly_budget=context.monthly_budget,
        buy_fee=context.buy_fees,
        sell_fee=context.sell_fees,
        fund_investment_limits=context.investment_limits,
        minimum_cash_reserve=context.minimum_cash_reserve,
        available_existing_cash=context.available_existing_cash,
        pending_sale_proceeds=context.pending_sale_proceeds,
        pending_sell_amounts=context.pending_sell_amounts,
        exit_fund_codes=list(context.exit_fund_codes),
        reuse_settled_sale_proceeds=context.reuse_settled_sale_proceeds,
        planned_purchase_days=context.planned_purchase_days,
        min_purchase_amount=context.min_purchase_amount,
        amount_step=context.amount_step,
        rebalance_enabled=context.rebalance_enabled,
        rebalance_trim_mode=context.rebalance_trim_mode,
    )


def recommend(request, market, *, outage=False):
    store = Mock()
    store.save_decision.return_value = "offline-decision"
    with (
        patch.object(routes, "default_audit_store", return_value=nullcontext(store)),
        patch.object(
            routes,
            "get_fund_data",
            return_value=(market, {code: code for code in market.columns}, []),
            side_effect=OSError("offline provider unavailable") if outage else None,
        ),
    ):
        result = asyncio.run(routes.get_current_recommendation(request))
    decision_input, decision_result, _ = store.save_decision.call_args.args
    return result, (decision_input.as_of, decision_result.execution_plan)


def advice_by_code(recommendation):
    return {row["code"]: row for row in recommendation["fund_advice"]}


def assert_money(actual, expected):
    assert actual == pytest.approx(expected, abs=MONEY_TOLERANCE, rel=0)


@PROPERTY
@given(
    risk=st.integers(1, 5_000),
    safe=st.integers(100, 5_000),
    cash=st.integers(1, 1_000),
    deficit=st.integers(1, 90),
    safe_growth=st.integers(1, 1_000),
    fee=FEE,
)
def test_p1_separate_cash_and_risk_free_and_reject_foreign_assets(
    risk, safe, cash, deficit, safe_growth, fee
):
    holdings = {"A": risk, "RiskFree": safe}
    state = PortfolioState(holdings, cash)
    weights = {"A": 0.5, "RiskFree": 0.5}
    nav = pd.DataFrame(
        {"A": [1.0, 1.0], "RiskFree": [1.0, 1.0 + safe_growth / 10_000]},
        index=pd.date_range(AS_OF, periods=2, freq="ME"),
    )
    replay = backtest.backtest_fixed_target(
        nav,
        weights,
        0,
        initial_holdings=holdings,
        initial_cash=cash,
        rebalance_enabled=False,
        minimum_cash_reserve=cash,
    )
    opening, closing = replay["attribution"].values()
    assert opening["Cash"] == closing["Cash"] == cash
    assert opening["RiskFree"] == safe
    assert_money(closing["RiskFree"], safe * nav["RiskFree"].iloc[-1])
    assert_money(replay["final_value"], risk + closing["RiskFree"] + cash)

    context = ExecutionContext(
        monthly_budget=0,
        minimum_cash_reserve=cash + deficit,
        sell_fees={"RiskFree": fee},
    )
    repair = monthly_plan(state, weights, context)
    gross = (Decimal(str(deficit)) / (1 - Decimal(str(fee)))).quantize(
        Decimal(".01"), ROUND_CEILING
    )
    assert_money(repair.risk_free_gross_sell, float(gross))
    assert repair.cash_after == cash
    assert repair.cash_reserve_shortfall == deficit
    assert_money(
        repair.pending_sale_proceeds,
        float(
            gross - (gross * Decimal(str(fee))).quantize(Decimal(".01"), ROUND_HALF_UP)
        ),
    )

    with pytest.raises(ValueError, match=r"weights.*outside.*FOREIGN"):
        monthly_plan(state, {"A": 0.25, "RiskFree": 0.5, "FOREIGN": 0.25}, context)
    with pytest.raises(ValueError, match=r"current_holdings.*outside.*FOREIGN"):
        monthly_plan(
            replace(state, holdings={**holdings, "FOREIGN": risk}), weights, context
        )


@pytest.mark.parametrize("settled", [False, True], ids=["unsettled", "settled"])
@PROPERTY
@given(account=funded_account(), opening_receivable=MONEY)
def test_p2_fund_flows_and_fees_conserve_wealth(settled, account, opening_receivable):
    state, weights, context = account
    weights = {
        "A": weights["A"] + weights["B"],
        "B": 0,
        "RiskFree": weights["RiskFree"],
    }
    context = replace(
        context,
        allow_sales=True,
        exit_fund_codes=("B",),
        reuse_settled_sale_proceeds=settled,
        pending_sale_proceeds=opening_receivable,
    )
    if settled:
        with pytest.raises(ValueError, match="reuse_settled"):
            monthly_plan(state, weights, context)
        return
    result = monthly_plan(state, weights, context)
    assert result.funds["B"].gross_sell == state.holdings["B"]
    assert result.funds["B"].gross_buy == 0

    gross_buy = 0.0
    net_sales = 0.0
    closing_holdings = 0.0
    fees = 0.0
    for code in CODES:
        opening = state.holdings[code]
        if code == "RiskFree":
            buy, sell, closing = (
                result.risk_free_gross_buy,
                result.risk_free_gross_sell,
                result.risk_free_after,
            )
            proceeds = result.total_net_sell_proceeds - sum(
                fund.net_sell_proceeds for fund in result.funds.values()
            )
        else:
            fund = result.funds[code]
            buy, sell, closing, proceeds = (
                fund.gross_buy,
                fund.gross_sell,
                fund.executable_holding,
                fund.net_sell_proceeds,
            )
            assert fund.current_holding == opening

        buy_fee = buy - float(
            (Decimal(str(buy)) / (1 + Decimal(str(context.buy_fees[code])))).quantize(
                Decimal(".01"), ROUND_HALF_UP
            )
        )
        sell_fee = float(
            (Decimal(str(sell)) * Decimal(str(context.sell_fees[code]))).quantize(
                Decimal(".01"), ROUND_HALF_UP
            )
        )
        assert_money(buy, closing - (opening - sell) + buy_fee)
        assert_money(sell, proceeds + sell_fee)
        if buy > 0:
            assert buy >= context.min_purchase_amount
            step = context.amount_step
            assert_money(buy, round(buy / step) * step)
        gross_buy += buy
        net_sales += proceeds
        closing_holdings += closing
        fees += buy_fee + sell_fee

    assert_money(result.transaction_fees, fees)
    assert_money(result.total_gross_buy + result.risk_free_gross_buy, gross_buy)
    assert_money(result.reused_sale_proceeds, net_sales if settled else 0)
    assert_money(result.total_net_sell_proceeds, net_sales)
    assert_money(
        result.pending_sale_proceeds, opening_receivable + (0 if settled else net_sales)
    )
    assert_money(
        result.cash_after,
        state.cash + context.monthly_budget + (net_sales if settled else 0) - gross_buy,
    )
    assert_money(
        sum(state.holdings.values())
        + state.cash
        + opening_receivable
        + context.monthly_budget,
        closing_holdings + result.cash_after + result.pending_sale_proceeds + fees,
    )
    assert_money(result.accounting_error, 0)


@PROPERTY
@given(
    scenario=st.sampled_from(
        [
            "cash_floor",
            "receivable",
            "pending_order",
            "all_capped",
            "zero_budget",
            "outage",
        ]
    ),
    cash=st.integers(1, 200),
    amount=st.integers(1, 2_000),
    safe=st.integers(1, 1_000),
    fee=FEE,
)
@example(scenario="cash_floor", cash=20, amount=30, safe=10, fee=0.01)
@example(scenario="receivable", cash=20, amount=100, safe=10, fee=0)
@example(scenario="pending_order", cash=20, amount=100, safe=10, fee=0.01)
@example(scenario="all_capped", cash=20, amount=100, safe=10, fee=0)
@example(scenario="zero_budget", cash=20, amount=100, safe=10, fee=0)
@example(scenario="outage", cash=20, amount=100, safe=10, fee=0)
def test_p3_cash_reserve_settlement_and_fallback(scenario, cash, amount, safe, fee):
    state = PortfolioState({"A": amount, "B": 0, "RiskFree": safe}, cash)
    weights = {"A": 0, "B": 0.75, "RiskFree": 0.25}
    budget = amount if scenario in {"all_capped", "outage"} else 0
    reserve = cash + (amount if scenario in {"cash_floor", "pending_order"} else 0)
    opening_receivable = amount if scenario == "receivable" else 0
    context = ExecutionContext(
        monthly_budget=budget,
        minimum_cash_reserve=reserve,
        pending_sale_proceeds=opening_receivable,
        pending_sell_amounts={"A": amount} if scenario == "pending_order" else {},
        exit_fund_codes=("A",) if scenario == "pending_order" else (),
        sell_fees={code: fee for code in CODES},
        investment_limits={code: {"monthly_limit": 0} for code in CODES}
        if scenario == "all_capped"
        else {},
    )
    market = pd.DataFrame(1.0, columns=CODES, index=[AS_OF])
    recommendation, _ = recommend(
        online_request(state, weights, context), market, outage=scenario == "outage"
    )
    rows = advice_by_code(recommendation)
    assert set(CODES) | {"Cash"} <= set(rows)
    assert all(row["reason"] for row in rows.values())
    closing_cash = rows["Cash"]["executable_holding"]
    receivable = recommendation["pending_sale_proceeds"]
    gross_buys = sum(
        row["amount"]
        for code, row in rows.items()
        if code in CODES and row["action"] == "Buy"
    )
    assert closing_cash >= 0
    assert_money(closing_cash, cash + budget - gross_buys)
    assert recommendation["cash_reserve_shortfall"] == max(0, reserve - closing_cash)
    assert recommendation["cash_reserve_shortfall"] <= max(0, reserve - cash)
    assert gross_buys <= max(0, cash + budget - reserve) + MONEY_TOLERANCE
    assert receivable >= opening_receivable
    if receivable:
        assert rows["PendingCash"]["executable_holding"] == receivable
    if scenario in {"receivable", "pending_order"}:
        assert recommendation["rebalancing"]["status"] == "awaiting_existing_orders"
        assert rows["A"]["action"] != "Sell"
    if scenario == "receivable":
        assert receivable == opening_receivable
    if scenario == "cash_floor":
        assert recommendation["cash_reserve_shortfall"] == amount
        assert receivable > 0
    if scenario == "all_capped":
        assert gross_buys == 0
        assert closing_cash == cash + budget
        assert recommendation["execution_allocation"]["unspent_reason"]
    if scenario == "zero_budget":
        assert gross_buys == 0
        assert closing_cash == cash
    if scenario == "outage":
        assert recommendation["fallback_used"]
        assert recommendation["warnings"]
    assert_money(
        sum(state.holdings.values()) + cash + budget + opening_receivable,
        sum(rows[code]["executable_holding"] for code in CODES)
        + closing_cash
        + receivable
        + recommendation["transaction_fees"],
    )


@pytest.mark.parametrize("mixed", [False, True], ids=["pure-risk-free", "mixed"])
@PROPERTY
@given(
    risk=st.integers(1, 3_000),
    safe=st.integers(1, 3_000),
    cash=MONEY,
    budget=MONEY,
    swing=st.integers(1, 200),
    inactive_days=st.integers(2, 65),
    degraded=st.sampled_from(["partial", "unsupported"]),
)
def test_p4_inactive_history_and_quality_cannot_pollute_projected_risk(
    mixed, risk, safe, cash, budget, swing, inactive_days, degraded
):
    dates = pd.bdate_range(end=AS_OF, periods=66)
    active = pd.DataFrame(
        {"RiskFree": [1 + n / 100_000 for n in range(66)]}, index=dates
    )
    if mixed:
        active["A"] = [1 + (-1) ** n * swing / 10_000 for n in range(66)]
    state = PortfolioState(
        {"RiskFree": safe, "X": 0, **({"A": risk} if mixed else {})}, cash
    )
    weights = {"RiskFree": 0.5 if mixed else 1, "X": 0, **({"A": 0.5} if mixed else {})}
    request = online_request(
        state, weights, ExecutionContext(monthly_budget=budget, exit_fund_codes=("X",))
    )
    market = active.resample("ME").last().assign(X=1.0)[list(weights)]

    def recommendation(history, status):
        frame = market.copy()
        frame.attrs["return_quality"] = {
            **{code: ReturnQuality("verified", True) for code in active},
            "X": ReturnQuality(status, status == "verified"),
        }
        frame.attrs["daily_total_return_observed"] = active.join(history, how="outer")
        frame.attrs["monthly_total_return"] = market.copy()
        body, _ = recommend(request, frame)
        return body

    weekdays = pd.Series(1.0, index=dates, name="X")
    calendar_dates = pd.date_range(end=AS_OF, periods=inactive_days, freq="D")
    short = pd.Series(
        [1 + n / 1_000 for n in range(inactive_days)], index=calendar_dates, name="X"
    )
    baseline = recommendation(weekdays, "verified")
    expected_risk = baseline["projected_account_risk"]
    assert expected_risk["status"] != "unavailable"
    assert expected_risk["observations"] == len(dates) - 1
    assert expected_risk["cash_and_receivables_return"] == 0
    for changed in (
        recommendation(short, "verified"),
        recommendation(weekdays, degraded),
    ):
        assert changed["projected_account_risk"] == expected_risk
        assert changed["fund_advice"] == baseline["fund_advice"]
        for key in (
            "projected_total_wealth",
            "projected_cash",
            "cash_reserve_shortfall",
            "pending_sale_proceeds",
            "transaction_fees",
        ):
            assert changed[key] == baseline[key]
    assert advice_by_code(baseline)["X"]["amount"] == 0


def assert_buy_limit(gross, limit, fee, days, minimum, step):
    """Independent bound on gross cash and a feasible count of daily batches."""
    if gross == 0:
        return
    step = Decimal(str(step))
    amount = (Decimal(str(gross)) / step).to_integral_value() * step
    assert_money(gross, float(amount))
    scale = 1 + Decimal(str(fee)) if limit.get("limit_basis") == "net_asset_add" else 1
    monthly_cap = (limit["monthly_limit"] - limit.get("monthly_used", 0)) * scale
    assert amount <= monthly_cap

    def daily_cap(remaining):
        return (remaining * scale / step).to_integral_value(rounding=ROUND_FLOOR) * step

    today = max(0, limit["daily_limit"] - limit.get("daily_used", 0))
    caps = [daily_cap(today)] + [daily_cap(limit["daily_limit"])] * (days - 1)
    caps = sorted((cap for cap in caps if cap >= minimum), reverse=True)
    assert any(
        count * minimum <= amount <= sum(caps[:count])
        for count in range(1, len(caps) + 1)
    )


@PROPERTY
@given(
    changed_limit=investment_limit(),
    fee=FEE,
    days=st.integers(2, 21),
    own_cap=st.integers(1, 100),
    holdings=st.tuples(*(st.integers(1, 100) for _ in range(3))),
    cash=MONEY,
)
def test_p5_one_funds_limits_do_not_leak_to_other_funds(
    changed_limit, fee, days, own_cap, holdings, cash
):
    state = PortfolioState(dict(zip(("A", "B", "C"), holdings)), cash=cash)
    weights = dict.fromkeys(state.holdings, 1 / 3)
    other_limit = {"daily_limit": own_cap, "monthly_limit": own_cap}
    changed = {"A": changed_limit, "B": other_limit}
    original = {
        "A": {
            "daily_limit": 5_000,
            "monthly_limit": 5_000,
            "limit_basis": changed_limit["limit_basis"],
        },
        "B": other_limit,
    }
    context = ExecutionContext(
        monthly_budget=3_000,
        buy_fees=dict.fromkeys(state.holdings, fee),
        planned_purchase_days=days,
        min_purchase_amount=1,
        rebalance_enabled=False,
    )
    market = pd.DataFrame(1.0, columns=list(weights), index=[AS_OF])
    by_case = []
    for limits in (original, changed):
        request = online_request(
            state, weights, replace(context, investment_limits=limits)
        )
        body, _ = recommend(request, market)
        rows = advice_by_code(body)
        by_case.append(rows)
        for code, limit in limits.items():
            assert_buy_limit(
                rows[code]["amount"], limit, fee, days, 1, context.amount_step
            )
        assert rows["B"]["monthly_buy_limit"] == own_cap
        assert rows["B"]["limit_applied"] is True
        assert rows["B"]["unspent_reason"] == "monthly_limit_reached"
        assert rows["C"]["monthly_buy_limit"] is None
        assert rows["C"]["limit_applied"] is False
        assert rows["C"]["unspent_reason"] not in {
            "monthly_limit_zero",
            "monthly_limit_reached",
        }
    for code in ("B", "C"):
        for field in ("monthly_buy_limit", "limit_applied"):
            assert by_case[0][code][field] == by_case[1][code][field]


@pytest.mark.parametrize("exit_b", [False, True], ids=["rebalance", "explicit-exit"])
@PROPERTY
@given(account=funded_account(), settle_exit=st.booleans())
def test_p6_online_and_replay_share_the_first_month_plan(exit_b, account, settle_exit):
    state, weights, context = account
    if exit_b:
        weights = {**weights, "A": weights["A"] + weights["B"], "B": 0}
        context = replace(
            context, exit_fund_codes=("B",), reuse_settled_sale_proceeds=settle_exit
        )
        if settle_exit:
            with pytest.raises(ValueError, match="reuse_settled"):
                monthly_plan(state, weights, context)
            return
    market = pd.DataFrame(1.0, columns=CODES, index=[AS_OF])
    online, (decision_time, live_plan) = recommend(
        online_request(state, weights, context), market
    )
    # Use the exact instant recorded by the live path when constructing the replay.
    replay_market = market.set_axis([decision_time])
    replay_plans = []

    def capture_replay_plan(**kwargs):
        plan = plan_month(**kwargs)
        replay_plans.append(plan)
        return plan

    with patch.object(
        backtest, "plan_month", side_effect=capture_replay_plan
    ) as shared_planner:
        replay = backtest.backtest_fixed_target(
            replay_market,
            weights,
            context.monthly_budget,
            rebalance_trim_mode=context.rebalance_trim_mode,
            initial_holdings=state.holdings,
            initial_cash=state.cash,
            buy_fee=context.buy_fees,
            sell_fee=context.sell_fees,
            fund_investment_limits=context.investment_limits,
            minimum_cash_reserve=context.minimum_cash_reserve,
            available_existing_cash=context.available_existing_cash,
            planned_purchase_days=context.planned_purchase_days,
            min_purchase_amount=context.min_purchase_amount,
            amount_step=context.amount_step,
            exit_fund_codes=context.exit_fund_codes,
            reuse_settled_sale_proceeds=context.reuse_settled_sale_proceeds,
        )
    shared_planner.assert_called_once()
    assert shared_planner.call_args.kwargs["as_of"] == decision_time
    replay_plan = replay_plans[0]
    for field in (
        "total_gross_buy",
        "total_gross_sell",
        "total_net_sell_proceeds",
        "reused_sale_proceeds",
        "risk_free_gross_buy",
        "risk_free_gross_sell",
        "risk_free_after",
        "cash_after",
        "cash_reserve_shortfall",
        "pending_sale_proceeds",
        "reserve_repair_pending_proceeds",
        "transaction_fees",
    ):
        assert getattr(replay_plan, field) == getattr(live_plan, field), field
    assert online["rebalancing"] == replay_plan.allocation_diagnostics["rebalancing"]
    assert online["rebalancing"]["trim_mode"] == context.rebalance_trim_mode
    conditional = "conditional_buys_after_settlement"
    assert replay_plan.allocation_diagnostics["rebalancing"].get(conditional) == (
        live_plan.allocation_diagnostics["rebalancing"].get(conditional)
    )
    period = decision_time.strftime("%Y-%m")
    execution = replay["execution"][period]
    holdings = replay["attribution"][period]
    rows = advice_by_code(online)
    for code, trade in execution["funds"].items():
        row = rows[code]
        assert row["action"] == trade["action"]
        assert row["amount"] == (
            trade["gross_sell"] if row["action"] == "Sell" else trade["gross_buy"]
        )
        assert row["net_sale_proceeds"] == trade["net_sell_proceeds"]
        assert (
            row["executable_holding"] == trade["executable_holding"] == holdings[code]
        )
    assert rows["RiskFree"]["executable_holding"] == execution["risk_free_after"]
    assert rows["RiskFree"]["amount"] == (
        live_plan.risk_free_gross_sell or live_plan.risk_free_gross_buy
    )
    assert (
        rows["Cash"]["executable_holding"]
        == execution["cash_after"]
        == holdings["Cash"]
    )
    assert (
        online["pending_sale_proceeds"]
        == execution["pending_sale_proceeds"]
        == holdings["PendingCash"]
    )
    residuals = execution["allocation_diagnostics"]["constraint_residuals"]
    assert online["cash_reserve_shortfall"] == residuals["cash_reserve_shortfall"]
    assert_money(online["projected_total_wealth"], replay["final_value"])
    # The replay's public ledger has no total-fees field. At constant prices,
    # the loss of wealth after adding the external contribution is entirely fees.
    assert_money(
        online["transaction_fees"], replay["total_invested"] - replay["final_value"]
    )
