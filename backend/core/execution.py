"""Cent-accurate cash settlement, reserve repair, and monthly plan execution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
import math

import pandas as pd

from core.domain import non_negative_number, unit_interval_number
from core.execution_optimizer import allocate_buy_amounts
from core.limits import (
    concentrated_min_buy,
    distribute_step_rounding_remainder,
    effective_period_gross_limit,
    max_executable_period_buy,
)

__all__ = [
    "EXECUTION_EPSILON",
    "Capital",
    "ExecutionResult",
    "FundExecution",
    "capital_for",
    "distribute_step_rounding_remainder",
    "execute_monthly_plan",
    "floor_cash",
    "minimum_sale",
    "money",
    "net_buy",
    "net_sale",
    "repair_gross",
    "repair_sales",
]

EXECUTION_EPSILON = 1e-9


def money(v, rounding=ROUND_HALF_UP) -> float:
    return float(Decimal(str(v)).quantize(Decimal("0.01"), rounding=rounding))


def floor_cash(v) -> float:
    return money(v, ROUND_FLOOR)


def net_buy(gross, rate) -> float:
    return money(Decimal(str(gross)) / (1 + Decimal(str(rate))))


def net_sale(gross, rate) -> float:
    g = Decimal(str(money(gross)))
    return money(g - Decimal(str(money(g * Decimal(str(rate))))))


def repair_gross(need, rate) -> float:
    return money(Decimal(str(need)) / (1 - Decimal(str(rate))), ROUND_CEILING)


def minimum_sale(buy, upper, fee) -> float:
    lo, hi = 0, round(100 * upper)
    while lo < hi:
        mid = (lo + hi) // 2
        if net_sale(mid / 100, fee) >= buy:
            hi = mid
        else:
            lo = mid + 1
    return lo / 100


@dataclass(frozen=True)
class Capital:
    budget: float
    base: float
    carry: float
    deficit: float
    pending: float
    repair: float


def capital_for(state, context) -> Capital:
    c, m, a, r = (
        state.cash,
        context.monthly_budget,
        context.available_existing_cash,
        context.minimum_cash_reserve,
    )
    budget = min(m + a, max(0, c + m - r))
    if (
        a > c + 1e-9
        or context.carry_cash > min(c - a, max(0, c + m - r - budget)) + 1e-8
    ):
        raise ValueError(
            "carry_cash or available_existing_cash cannot exceed available cash after reserve"
        )
    carry = context.carry_cash if context.carry_confirmed else 0.0
    deficit, repair = max(0, r - c - m), context.pending_reserve_proceeds
    pending = context.pending_sale_proceeds - repair
    base = max(
        0,
        sum(state.holdings.values())
        + budget
        + carry
        + pending
        - max(0, deficit - repair),
    )
    return Capital(budget, base, carry, deficit, pending, repair)


def repair_sales(codes, sellable, sales, fees, required, pending, rf_fee):
    rates = {**fees, "RiskFree": rf_fee}
    need = money(
        required
        - sum(net_sale(v, rates[k]) for k, v in (*pending.items(), *sales.items()))
    )
    repairs = {}
    for code in ["RiskFree", *sorted(codes, key=lambda k: (rates[k], k))]:
        if need <= 0:
            break
        if sales.get(code, 0) > 0 or pending.get(code, 0) > 0:
            continue
        if (
            gross := min(floor_cash(sellable[code]), repair_gross(need, rates[code]))
        ) > 0:
            repairs[code] = gross
            need = money(need - net_sale(gross, rates[code]))
    return repairs, sum(net_sale(g, rates[k]) for k, g in repairs.items()), max(0, need)


@dataclass(frozen=True)
class FundExecution:
    code: str
    current_holding: float
    target_holding: float
    executable_holding: float
    allocation_state: str
    gross_buy: float
    gross_sell: float
    net_sell_proceeds: float
    buy_fee_rate: float
    sell_fee_rate: float
    execution_role: str
    buy_source: str

    @property
    def gap(self) -> float:
        return self.target_holding - self.current_holding

    @property
    def action(self) -> str:
        return (
            "Sell"
            if self.gross_sell > EXECUTION_EPSILON
            else ("Buy" if self.gross_buy > EXECUTION_EPSILON else "Hold")
        )


@dataclass(frozen=True)
class ExecutionResult:
    funds: Mapping[str, FundExecution]
    total_gross_buy: float
    total_gross_sell: float
    total_net_sell_proceeds: float
    reused_sale_proceeds: float
    cash_after: float
    current_risk_free: float
    target_risk_free: float
    risk_free_after: float
    target_cash: float
    accounting_error: float
    allocation_diagnostics: Mapping[str, object]
    cash_reserve_shortfall: float = 0.0
    pending_sale_proceeds: float = 0.0
    reserve_repair_pending_proceeds: float = 0.0
    risk_free_gross_buy: float = 0.0
    risk_free_gross_sell: float = 0.0
    transaction_fees: float = 0.0


def _nn(value, name: str) -> float:
    return non_negative_number(value, name, epsilon=EXECUTION_EPSILON)


def _fee(value, name: str) -> float:
    return unit_interval_number(value, name, include_one=False)


def execute_monthly_plan(
    *,
    fund_codes: Sequence[str],
    current_holdings: Mapping[str, float],
    target_holdings: Mapping[str, float],
    target_weights: Mapping[str, float],
    current_cash: float,
    monthly_budget: float,
    buy_fees: Mapping[str, float] | None,
    sell_fees: Mapping[str, float] | None,
    investment_limits: Mapping[str, object] | None,
    timestamp=None,
    minimum_cash_reserve: float = 0.0,
    exit_fund_codes: Sequence[str] | None = None,
    reuse_settled_sale_proceeds: bool = False,
    current_risk_free: float = 0.0,
    target_risk_free: float = 0.0,
    target_cash: float = 0.0,
    can_manage_risk_free: bool = False,
    target_has_risk_free: bool = False,
    independent_gaps: bool = False,
    allocation_method: str = "proportional_gap",
    execution_covariance: pd.DataFrame | None = None,
    substitute_for: Mapping[str, str] | None = None,
    planned_purchase_days: int | None = None,
    min_purchase_amount: float = 0.0,
    amount_step: float = 0.01,
    repair_cash_reserve: bool = False,
    available_existing_cash: float = 0.0,
    planned_sales: Mapping[str, float] | None = None,
    redemption_limits: Mapping[str, float] | None = None,
    pending_sell_amounts: Mapping[str, float] | None = None,
    existing_pending_proceeds: float = 0.0,
) -> ExecutionResult:
    codes = list(dict.fromkeys(fund_codes))
    code_set, exits = set(codes), set(exit_fund_codes or ())
    buy_fees, sell_fees = buy_fees or {}, sell_fees or {}
    planned_sales, pending_sell_amounts, redemption_limits = (
        planned_sales or {},
        pending_sell_amounts or {},
        redemption_limits or {},
    )

    for label, src in (
        ("current_holdings", current_holdings),
        ("target_holdings", target_holdings),
    ):
        if bad := sorted(
            c
            for c, v in src.items()
            if c not in code_set and _nn(v, f"{label} {c}") > 0
        ):
            raise ValueError(
                f"{label} contain assets outside the execution universe: "
                + ", ".join(bad)
            )
    if bad := sorted(exits - code_set):
        raise ValueError(
            "exit_fund_codes contain assets outside the current analysis universe: "
            + ", ".join(bad)
        )

    current = {c: _nn(current_holdings.get(c, 0.0), f"holding {c}") for c in codes}
    targets = {c: _nn(target_holdings.get(c, 0.0), f"target {c}") for c in codes}
    weights = {c: _nn(target_weights.get(c, 0.0), f"weight {c}") for c in codes}
    if bad := sorted(
        c
        for c in exits
        if targets[c] > EXECUTION_EPSILON or weights[c] > EXECUTION_EPSILON
    ):
        raise ValueError(
            "exit_fund_codes must have zero target weight: " + ", ".join(bad)
        )

    cash_before, ext_budget, cash_reserve = (
        _nn(current_cash, "current_cash"),
        _nn(monthly_budget, "monthly_budget"),
        _nn(minimum_cash_reserve, "minimum_cash_reserve"),
    )
    rf_before, rf_target = (
        _nn(current_risk_free, "current_risk_free"),
        _nn(target_risk_free, "target_risk_free"),
    )
    avail_cash, existing_pending = (
        _nn(available_existing_cash, "available_existing_cash"),
        _nn(existing_pending_proceeds, "existing_pending_proceeds"),
    )
    min_purch, step = (
        _nn(min_purchase_amount, "min_purchase_amount"),
        _nn(amount_step, "amount_step"),
    )
    if avail_cash > cash_before + EXECUTION_EPSILON:
        raise ValueError("available_existing_cash cannot exceed current_cash")
    if any(
        set(m) - (code_set | {"RiskFree"})
        for m in (planned_sales, pending_sell_amounts, redemption_limits)
    ):
        raise ValueError("sell settings contain assets outside the execution universe")
    if reuse_settled_sale_proceeds or step <= 0:
        raise ValueError(
            "reuse_settled_sale_proceeds is retired"
            if reuse_settled_sale_proceeds
            else "amount_step must be positive"
        )
    cash_target = max(cash_reserve, _nn(target_cash, "target_cash"))

    def sellable_for(code: str, holding: float) -> float:
        pend = _nn(pending_sell_amounts.get(code, 0), f"pending sell {code}")
        if pend > holding + EXECUTION_EPSILON:
            raise ValueError(f"pending sell {code} exceeds current holding")
        return (
            0.0
            if pend
            else floor_cash(
                max(
                    0.0,
                    min(
                        holding,
                        _nn(
                            redemption_limits.get(code, holding),
                            f"redemption limit {code}",
                        ),
                    ),
                )
            )
        )

    sellable = {c: sellable_for(c, v) for c, v in current.items()}
    safe_sellable = sellable_for("RiskFree", rf_before)
    sell_amounts = {
        c: sellable[c]
        if c in exits
        else min(sellable[c], _nn(planned_sales.get(c, 0), f"planned sale {c}"))
        for c in codes
    }
    sell_rates = {c: _fee(sell_fees.get(c, 0.0), f"sell fee {c}") for c in codes}
    rf_sell_fee, rf_buy_fee = (
        _fee(sell_fees.get("RiskFree", 0.0), "RiskFree sell fee"),
        _fee(buy_fees.get("RiskFree", 0.0), "RiskFree buy fee"),
    )
    rf_sale = min(
        safe_sellable, _nn(planned_sales.get("RiskFree", 0), "planned safe sale")
    )

    rem_shortfall = repair_net_sell = 0.0
    if repair_cash_reserve:
        repairs, repair_net_sell, rem_shortfall = repair_sales(
            codes,
            {**sellable, "RiskFree": safe_sellable},
            sell_amounts,
            sell_rates,
            cash_reserve - cash_before - ext_budget - existing_pending,
            pending_sell_amounts,
            rf_sell_fee,
        )
        rf_sale = repairs.pop("RiskFree", 0.0)
        sell_amounts.update(repairs)

    net_sells = {c: net_sale(sell_amounts[c], sell_rates[c]) for c in codes}
    total_gross_sell = sum(sell_amounts.values()) + rf_sale
    total_net_sell = money(sum(net_sells.values()) + net_sale(rf_sale, rf_sell_fee))
    post_sell = {c: current[c] - sell_amounts[c] for c in codes}
    agg_gap = (
        sum(max(0.0, targets[c] - post_sell[c]) for c in codes)
        if independent_gaps
        else max(0.0, sum(targets.values()) - sum(post_sell.values()))
    )
    reserve_liq = cash_before + ext_budget
    max_cash = min(ext_budget + avail_cash, max(0.0, reserve_liq - cash_reserve))

    limits_map, owners = dict(investment_limits or {}), substitute_for or {}
    blocked = {
        owners.get(c, c)
        for c in codes
        if sell_amounts[c] or pending_sell_amounts.get(c, 0)
    }
    for c in codes:
        if c in exits or owners.get(c, c) in blocked:
            limits_map[c] = {"monthly_limit": 0}
    for c, amt in (
        *pending_sell_amounts.items(),
        *sell_amounts.items(),
        ("RiskFree", rf_sale),
    ):
        if amt > EXECUTION_EPSILON:
            limits_map[c] = {"monthly_limit": 0}

    buy_rates = {c: _fee(buy_fees.get(c, 0.0), f"buy fee {c}") for c in codes}
    lim_kw = dict(
        timestamp=timestamp,
        planned_purchase_days=planned_purchase_days,
        min_purchase_amount=min_purch,
        amount_step=step,
    )
    eff_limits = {
        c: {"monthly_limit": eg, "limit_basis": "gross_cash_out"}
        for c in codes
        if (cfg := limits_map.get(c)) is not None
        and math.isfinite(
            eg := effective_period_gross_limit(cfg, buy_fee_rate=buy_rates[c], **lim_kw)
        )
    }
    allocation = allocate_buy_amounts(
        fund_codes=codes,
        post_sell_holdings=post_sell,
        target_holdings=targets,
        target_weights=weights,
        buy_fees=buy_rates,
        max_cash_to_spend=max_cash,
        investment_limits=eff_limits,
        timestamp=timestamp,
        allocation_method=allocation_method,
        covariance=execution_covariance,
        independent_gaps=independent_gaps,
        substitute_for=substitute_for,
        planned_purchase_days=planned_purchase_days,
    )

    def executable(code: str, gross: float) -> float:
        return max_executable_period_buy(
            gross, limits_map.get(code), buy_fee_rate=buy_rates[code], **lim_kw
        )

    sub_codes = set(owners)
    subs_by_p: dict[str, list[str]] = {}
    for s, p in owners.items():
        if p:
            subs_by_p.setdefault(p, []).append(s)

    def group_holding(code: str, buys: Mapping[str, float]) -> float:
        return float(
            sum(
                post_sell[m] + buys.get(m, 0.0) / (1.0 + buy_rates[m])
                for m in (code, *subs_by_p.get(code, ()))
                if m in post_sell
            )
        )

    buy_alloc = distribute_step_rounding_remainder(
        allocation.gross_allocations,
        executable=executable,
        max_cash_to_spend=max_cash,
        aggregate_net_gap=agg_gap,
        min_purchase_amount=min_purch,
        fees=buy_rates,
        amount_step=step,
        group_gap=lambda c, b: targets[c] - group_holding(c, b),
        substitute_for=substitute_for,
    )
    used_concentrated = False
    if min_purch > EXECUTION_EPSILON and any(
        allocation.gross_allocations.get(c, 0.0) > EXECUTION_EPSILON
        and buy_alloc.get(c, 0.0) <= EXECUTION_EPSILON
        for c in codes
    ):
        buy_alloc, used_concentrated = concentrated_min_buy(
            codes,
            sub_codes,
            weights,
            targets,
            buy_rates,
            max_cash,
            agg_gap,
            min_purch,
            step,
            buy_alloc,
            executable,
            group_holding,
        )

    fund_results = {}
    for c in codes:
        gb = float(buy_alloc.get(c, 0.0))
        is_sub = c in sub_codes and gb > EXECUTION_EPSILON
        state = (
            "EXIT"
            if c in exits
            else "REBALANCE"
            if planned_sales.get(c, 0) > EXECUTION_EPSILON
            and sell_amounts[c] > EXECUTION_EPSILON
            else "RESERVE_REPAIR"
            if sell_amounts[c] > EXECUTION_EPSILON
            else "ACTIVE_SUBSTITUTE"
            if is_sub
            else "ACTIVE"
            if weights[c] > EXECUTION_EPSILON
            else "NO_NEW_BUY"
        )
        fund_results[c] = FundExecution(
            code=c,
            current_holding=current[c],
            target_holding=targets[c],
            executable_holding=post_sell[c] + net_buy(gb, buy_rates[c]),
            allocation_state=state,
            gross_buy=gb,
            gross_sell=sell_amounts[c],
            net_sell_proceeds=net_sells[c],
            buy_fee_rate=buy_rates[c],
            sell_fee_rate=sell_rates[c],
            execution_role="substitute" if c in sub_codes else "strategic",
            buy_source="limit_substitute"
            if is_sub
            else ("target_gap" if gb > EXECUTION_EPSILON else "none"),
        )

    total_gb = sum(f.gross_buy for f in fund_results.values())
    cash_after, pending_proceeds, repair_pending = (
        cash_before + ext_budget - total_gb,
        total_net_sell,
        min(total_net_sell, repair_net_sell),
    )
    rf_after, rf_buy, rf_fee = rf_before - rf_sale, 0.0, 0.0
    if (
        target_has_risk_free
        and not rf_sale
        and not pending_sell_amounts.get("RiskFree", 0)
        and max_cash > total_gb
    ):
        rf_buy = max_executable_period_buy(
            min(max_cash - total_gb, max(0.0, rf_target - rf_after) * (1 + rf_buy_fee)),
            limits_map.get("RiskFree"),
            buy_fee_rate=rf_buy_fee,
            **lim_kw,
        )
        if rf_buy and net_buy(rf_buy, rf_buy_fee) > rf_target - rf_after + 1e-8:
            rf_buy = max_executable_period_buy(
                max(0, rf_buy - step),
                limits_map.get("RiskFree"),
                buy_fee_rate=rf_buy_fee,
                **lim_kw,
            )
        rf_net = net_buy(rf_buy, rf_buy_fee)
        rf_after, cash_after, rf_fee = (
            rf_after + rf_net,
            cash_after - rf_buy,
            rf_buy - rf_net,
        )

    buy_fee_cost = (
        sum(
            f.gross_buy - net_buy(f.gross_buy, f.buy_fee_rate)
            for f in fund_results.values()
        )
        + rf_fee
    )
    sell_fee_cost = total_gross_sell - total_net_sell
    acct_err = (
        (sum(current.values()) + rf_before + cash_before + ext_budget)
        - buy_fee_cost
        - sell_fee_cost
        - (
            sum(f.executable_holding for f in fund_results.values())
            + rf_after
            + cash_after
            + pending_proceeds
        )
    )
    if abs(acct_err) > 1e-6:
        raise RuntimeError(f"monthly execution accounting invariant failed: {acct_err}")
    shortfall = max(0.0, cash_reserve - cash_after)
    if (
        cash_after < -EXECUTION_EPSILON
        or shortfall > max(0.0, cash_reserve - reserve_liq) + EXECUTION_EPSILON
    ):
        raise RuntimeError("monthly execution violated available cash or reserve")

    diag = allocation.diagnostics.to_dict()
    rem_round = max(0.0, sum(allocation.gross_allocations.values()) - total_gb)
    if used_concentrated:
        diag["allocation_mode"], diag["risky_allocator_unspent_budget"] = (
            "concentrated_min_purchase_fallback",
            max(0.0, max_cash - total_gb),
        )
    else:
        diag["risky_allocator_unspent_budget"] = (
            float(diag["unspent_budget"]) + rem_round
        )
        if rem_round > EXECUTION_EPSILON:
            diag["unspent_reason"] = "purchase_amount_constraints"
    acct_unspent = max(0.0, max_cash - total_gb - rf_buy)
    diag["account_unspent_budget"] = diag["unspent_budget"] = acct_unspent
    if acct_unspent <= EXECUTION_EPSILON:
        diag["unspent_reason"] = None
    elif used_concentrated:
        diag["unspent_reason"] = "purchase_amount_constraints"
    diag["constraint_residuals"] = {
        "accounting_error": acct_err,
        "cash_reserve_shortfall": shortfall,
        "feasible": shortfall <= EXECUTION_EPSILON,
    }
    diag["remaining_repair_shortfall"] = rem_shortfall
    return ExecutionResult(
        funds=fund_results,
        total_gross_buy=total_gb,
        total_gross_sell=total_gross_sell,
        total_net_sell_proceeds=total_net_sell,
        reused_sale_proceeds=0.0,
        cash_after=cash_after,
        current_risk_free=rf_before,
        target_risk_free=rf_target,
        risk_free_after=rf_after,
        target_cash=cash_target,
        accounting_error=acct_err,
        allocation_diagnostics=diag,
        cash_reserve_shortfall=shortfall,
        pending_sale_proceeds=pending_proceeds,
        reserve_repair_pending_proceeds=repair_pending,
        risk_free_gross_buy=rf_buy,
        risk_free_gross_sell=rf_sale,
        transaction_fees=money(buy_fee_cost + sell_fee_cost),
    )
