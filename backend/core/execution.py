from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
import math
from typing import Mapping, Sequence

import pandas as pd

from core.execution_optimizer import allocate_buy_amounts
from core.limits import effective_period_gross_limit, max_executable_period_buy
from core.validation import non_negative_number, unit_interval_number


EXECUTION_EPSILON = 1e-9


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
        if self.gross_sell > EXECUTION_EPSILON:
            return "Sell"
        if self.gross_buy > EXECUTION_EPSILON:
            return "Buy"
        return "Hold"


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


def _non_negative(value, name: str) -> float:
    return non_negative_number(value, name, epsilon=EXECUTION_EPSILON)


def _fee_rate(value, name: str) -> float:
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
    timestamp,
    minimum_cash_reserve: float = 0.0,
    exit_fund_codes: Sequence[str] | None = None,
    reuse_settled_sale_proceeds: bool = False,
    current_risk_free: float = 0.0,
    target_risk_free: float = 0.0,
    target_cash: float = 0.0,
    can_manage_risk_free: bool = False,
    target_has_risk_free: bool = False,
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
    """Execute one fixed-budget contribution against theoretical target values."""
    codes = list(dict.fromkeys(fund_codes))
    code_set = set(codes)
    exits = set(exit_fund_codes or [])
    buy_fees = buy_fees or {}
    sell_fees = sell_fees or {}
    planned_sales = planned_sales or {}
    pending_sell_amounts = pending_sell_amounts or {}
    redemption_limits = redemption_limits or {}

    unknown_current = sorted(
        code
        for code, value in current_holdings.items()
        if code not in code_set and _non_negative(value, f"holding {code}") > 0
    )
    if unknown_current:
        raise ValueError(
            "current_holdings contain assets outside the execution universe: "
            + ", ".join(unknown_current)
        )
    unknown_targets = sorted(
        code
        for code, value in target_holdings.items()
        if code not in code_set and _non_negative(value, f"target {code}") > 0
    )
    if unknown_targets:
        raise ValueError(
            "target_holdings contain assets outside the execution universe: "
            + ", ".join(unknown_targets)
        )
    unknown_exits = sorted(exits - code_set)
    if unknown_exits:
        raise ValueError(
            "exit_fund_codes contain assets outside the current analysis universe: "
            + ", ".join(unknown_exits)
        )

    current = {
        code: _non_negative(current_holdings.get(code, 0.0), f"holding {code}")
        for code in codes
    }
    targets = {
        code: _non_negative(target_holdings.get(code, 0.0), f"target {code}")
        for code in codes
    }
    weights = {
        code: _non_negative(target_weights.get(code, 0.0), f"weight {code}")
        for code in codes
    }
    conflicting_exits = sorted(
        code
        for code in exits
        if targets[code] > EXECUTION_EPSILON or weights[code] > EXECUTION_EPSILON
    )
    if conflicting_exits:
        raise ValueError(
            "exit_fund_codes must have zero target weight: "
            + ", ".join(conflicting_exits)
        )

    cash_before = _non_negative(current_cash, "current_cash")
    external_budget = _non_negative(monthly_budget, "monthly_budget")
    cash_reserve = _non_negative(minimum_cash_reserve, "minimum_cash_reserve")
    risk_free_before = _non_negative(current_risk_free, "current_risk_free")
    risk_free_target = _non_negative(target_risk_free, "target_risk_free")
    available_existing_cash = _non_negative(
        available_existing_cash, "available_existing_cash"
    )
    existing_pending_proceeds = _non_negative(
        existing_pending_proceeds, "existing_pending_proceeds"
    )
    if available_existing_cash > cash_before + EXECUTION_EPSILON:
        raise ValueError("available_existing_cash cannot exceed current_cash")
    for mapping in (planned_sales, pending_sell_amounts, redemption_limits):
        if set(mapping) - (code_set | {"RiskFree"}):
            raise ValueError(
                "sell settings contain assets outside the execution universe"
            )

    def available_to_sell(code, holding):
        pending = _non_negative(
            pending_sell_amounts.get(code, 0), f"pending sell {code}"
        )
        if pending > holding + EXECUTION_EPSILON:
            raise ValueError(f"pending sell {code} exceeds current holding")
        limit = _non_negative(
            redemption_limits.get(code, holding), f"redemption limit {code}"
        )
        return max(0.0, min(holding - pending, limit))

    sellable = {code: available_to_sell(code, value) for code, value in current.items()}
    safe_sellable = available_to_sell("RiskFree", risk_free_before)
    cash_target = max(cash_reserve, _non_negative(target_cash, "target_cash"))
    minimum_purchase = _non_negative(min_purchase_amount, "min_purchase_amount")
    step = _non_negative(amount_step, "amount_step")
    if step <= 0:
        raise ValueError("amount_step must be positive")

    def executable_amount(value):
        units = (
            Decimal(str(max(0.0, value) + EXECUTION_EPSILON)) / Decimal(str(step))
        ).to_integral_value(rounding=ROUND_FLOOR)
        amount = float(units * Decimal(str(step)))
        return amount if amount >= minimum_purchase else 0.0

    sell_amounts = {
        code: sellable[code]
        if code in exits
        else min(
            sellable[code],
            _non_negative(planned_sales.get(code, 0), f"planned sale {code}"),
        )
        for code in codes
    }
    sell_fee_rates = {
        code: _fee_rate(sell_fees.get(code, 0.0), f"sell fee {code}") for code in codes
    }
    risk_free_sell_fee = _fee_rate(sell_fees.get("RiskFree", 0.0), "RiskFree sell fee")
    risk_free_buy_fee = _fee_rate(buy_fees.get("RiskFree", 0.0), "RiskFree buy fee")
    risk_free_sale = min(
        safe_sellable,
        _non_negative(planned_sales.get("RiskFree", 0), "planned safe sale"),
    )
    reserve_sales = dict.fromkeys(codes, 0.0)
    reserve_rf_net = 0.0
    if repair_cash_reserve:
        # Subtract nominal amounts before converting the required gross sale to float.
        def nominal(amount):
            return Decimal(str(amount))

        shortage = nominal(cash_reserve) - sum(
            map(nominal, (cash_before, external_budget, existing_pending_proceeds))
        )
        for code, value in pending_sell_amounts.items():
            fee = _fee_rate(sell_fees.get(code, 0), f"sell fee {code}")
            shortage -= nominal(_non_negative(value, f"pending sell {code}")) * (
                1 - nominal(fee)
            )
        shortage -= sum(
            nominal(sell_amounts[c]) * (1 - nominal(sell_fee_rates[c])) for c in codes
        )
        rf_net_rate = 1 - nominal(risk_free_sell_fee)
        required_rf = min(safe_sellable, float(shortage / rf_net_rate))
        added_rf_sale = max(0.0, required_rf - risk_free_sale)
        reserve_rf_net = added_rf_sale * (1 - risk_free_sell_fee)
        risk_free_sale = max(risk_free_sale, required_rf)
        shortage = max(0, shortage - nominal(risk_free_sale) * rf_net_rate)
        for code in sorted(codes, key=lambda item: (sell_fee_rates[item], item)):
            net_rate = 1 - nominal(sell_fee_rates[code])
            additional = min(
                nominal(sellable[code]) - nominal(sell_amounts[code]),
                shortage / net_rate,
            )
            sell_amounts[code] = float(nominal(sell_amounts[code]) + additional)
            reserve_sales[code] = float(additional) * (1 - sell_fee_rates[code])
            shortage -= additional * net_rate
            if shortage <= EXECUTION_EPSILON:
                break
    # Sum repair proceeds in the same asset order as total net proceeds below.
    reserve_repair_net_sell = sum(reserve_sales.values()) + reserve_rf_net
    net_sell_proceeds = {
        code: sell_amounts[code] * (1.0 - sell_fee_rates[code]) for code in codes
    }
    total_gross_sell = sum(sell_amounts.values()) + risk_free_sale
    total_net_sell = sum(net_sell_proceeds.values()) + risk_free_sale * (
        1 - risk_free_sell_fee
    )
    reusable_sales = total_net_sell if reuse_settled_sale_proceeds else 0.0
    post_sell_holdings = {code: current[code] - sell_amounts[code] for code in codes}

    aggregate_gap = sum(targets.values()) - sum(post_sell_holdings.values())
    contribution_for_funds = (
        external_budget if aggregate_gap > EXECUTION_EPSILON else 0.0
    )
    requested_buy_budget = (
        contribution_for_funds + available_existing_cash + reusable_sales
    )
    reserve_liquidity = cash_before + external_budget + reusable_sales
    if can_manage_risk_free:
        reserve_liquidity += (risk_free_before - risk_free_sale) * (
            1 - risk_free_sell_fee
        )
    spendable_liquidity = max(0.0, reserve_liquidity - cash_reserve)
    max_cash_to_spend = min(requested_buy_budget, spendable_liquidity)

    investment_limits = dict(investment_limits or {})
    for code in exits:
        investment_limits[code] = {"monthly_limit": 0}
    for code, pending in pending_sell_amounts.items():
        if pending > EXECUTION_EPSILON:
            investment_limits[code] = {"monthly_limit": 0}
    for code, sold in {**sell_amounts, "RiskFree": risk_free_sale}.items():
        if sold > EXECUTION_EPSILON:
            investment_limits[code] = {"monthly_limit": 0}
    buy_fee_rates = {
        code: _fee_rate(buy_fees.get(code, 0.0), f"buy fee {code}") for code in codes
    }
    effective_limits = {}
    for code in codes:
        raw_cfg = investment_limits.get(code)
        if raw_cfg is None:
            continue
        eff_gross = effective_period_gross_limit(
            raw_cfg,
            timestamp=timestamp,
            buy_fee_rate=buy_fee_rates[code],
            planned_purchase_days=planned_purchase_days,
            min_purchase_amount=minimum_purchase,
            amount_step=step,
        )
        if math.isfinite(eff_gross):
            effective_limits[code] = {
                "monthly_limit": eff_gross,
                "limit_basis": "gross_cash_out",
            }
    allocation = allocate_buy_amounts(
        fund_codes=codes,
        post_sell_holdings=post_sell_holdings,
        target_holdings=targets,
        target_weights=weights,
        buy_fees=buy_fee_rates,
        max_cash_to_spend=max_cash_to_spend,
        investment_limits=effective_limits,
        timestamp=timestamp,
        allocation_method=allocation_method,
        covariance=execution_covariance,
        substitute_for=substitute_for,
        planned_purchase_days=planned_purchase_days,
    )
    buy_allocations = {
        code: max_executable_period_buy(
            value,
            investment_limits.get(code),
            timestamp=timestamp,
            buy_fee_rate=buy_fee_rates[code],
            planned_purchase_days=planned_purchase_days,
            min_purchase_amount=minimum_purchase,
            amount_step=step,
        )
        for code, value in allocation.gross_allocations.items()
    }
    substitute_codes = set(substitute_for or {})
    subs_by_primary: dict[str, list[str]] = {}
    for sub, primary in (substitute_for or {}).items():
        if primary:
            subs_by_primary.setdefault(primary, []).append(sub)

    def _effective_group_holding(code: str, plan_buys: Mapping[str, float]) -> float:
        members = [code, *subs_by_primary.get(code, ())]
        return float(
            sum(
                post_sell_holdings[m] + plan_buys.get(m, 0.0) / (1.0 + buy_fee_rates[m])
                for m in members
                if m in post_sell_holdings
            )
        )

    used_concentrated_min_purchase = False
    if minimum_purchase > EXECUTION_EPSILON and any(
        allocation.gross_allocations.get(code, 0.0) > EXECUTION_EPSILON
        and buy_allocations.get(code, 0.0) <= EXECUTION_EPSILON
        for code in codes
    ):
        # When proportional splitting drops orders below min_purchase_amount,
        # compare (1) greedy top-up from rounded allocations and (2) seeding
        # minimum legal orders across eligible receivers before topping up,
        # picking the feasible plan with strictly lower L1 target deviation.
        def _l1_risky_deviation(plan_buys: Mapping[str, float]) -> float:
            return float(
                sum(
                    abs(_effective_group_holding(c, plan_buys) - targets[c])
                    for c in codes
                    if c not in substitute_codes
                )
            )

        def _greedy_top_up(seed_buys: dict[str, float]) -> dict[str, float]:
            plan = dict(seed_buys)
            rem_cash = max(0.0, max_cash_to_spend - sum(plan.values()))
            rem_agg = max(
                0.0,
                aggregate_gap
                - sum(plan.get(c, 0.0) / (1.0 + buy_fee_rates[c]) for c in codes),
            )
            eligible = []
            for c in codes:
                if c in substitute_codes or weights[c] <= EXECUTION_EPSILON:
                    continue
                rem_gap = max(0.0, targets[c] - _effective_group_holding(c, plan))
                if rem_gap > EXECUTION_EPSILON:
                    eligible.append((c, rem_gap, buy_fee_rates[c]))
            eligible.sort(key=lambda item: (-item[1], item[2], item[0]))

            for c, rem_gap, fee in eligible:
                if rem_cash <= EXECUTION_EPSILON or rem_agg <= EXECUTION_EPSILON:
                    break
                existing = plan.get(c, 0.0)
                max_add = min(
                    rem_cash,
                    rem_gap * (1.0 + fee),
                    rem_agg * (1.0 + fee),
                )
                feasible_total = max_executable_period_buy(
                    existing + max_add,
                    investment_limits.get(c),
                    timestamp=timestamp,
                    buy_fee_rate=fee,
                    planned_purchase_days=planned_purchase_days,
                    min_purchase_amount=minimum_purchase,
                    amount_step=step,
                )
                added = max(0.0, feasible_total - existing)
                if added > EXECUTION_EPSILON:
                    plan[c] = feasible_total
                    rem_cash = max(0.0, rem_cash - added)
                    rem_agg = max(0.0, rem_agg - added / (1.0 + fee))
            return plan

        candidate_top_up = _greedy_top_up(dict(buy_allocations))

        # Candidate 2: seed minimum legal orders across eligible funds first,
        # then distribute remaining budget (allows trimming a partial order to
        # unlock a second receiver that meets min_purchase_amount).
        seeded = {c: 0.0 for c in codes}
        seed_rem_cash = max_cash_to_spend
        seed_rem_agg = max(0.0, aggregate_gap)
        seed_candidates = sorted(
            (
                (
                    c,
                    max(0.0, targets[c] - _effective_group_holding(c, seeded)),
                    buy_fee_rates[c],
                )
                for c in codes
                if c not in substitute_codes
                and weights[c] > EXECUTION_EPSILON
                and targets[c] - _effective_group_holding(c, seeded) > EXECUTION_EPSILON
            ),
            key=lambda item: (-item[1], item[2], item[0]),
        )
        min_order_units = (
            Decimal(str(minimum_purchase)) / Decimal(str(step))
        ).to_integral_value(rounding=ROUND_FLOOR)
        min_legal = float(min_order_units * Decimal(str(step)))
        if min_legal + EXECUTION_EPSILON < minimum_purchase:
            min_legal = float((min_order_units + 1) * Decimal(str(step)))

        for c, rem_gap, fee in seed_candidates:
            if seed_rem_cash + EXECUTION_EPSILON < min_legal:
                break
            max_for_fund = min(
                seed_rem_cash,
                rem_gap * (1.0 + fee),
                seed_rem_agg * (1.0 + fee),
            )
            if max_for_fund + EXECUTION_EPSILON < min_legal:
                continue
            seed_buy = max_executable_period_buy(
                min(min_legal, max_for_fund),
                investment_limits.get(c),
                timestamp=timestamp,
                buy_fee_rate=fee,
                planned_purchase_days=planned_purchase_days,
                min_purchase_amount=minimum_purchase,
                amount_step=step,
            )
            if seed_buy > EXECUTION_EPSILON:
                seeded[c] = seed_buy
                seed_rem_cash = max(0.0, seed_rem_cash - seed_buy)
                seed_rem_agg = max(0.0, seed_rem_agg - seed_buy / (1.0 + fee))
        candidate_seeded = _greedy_top_up(seeded)

        baseline_rounded = dict(buy_allocations)
        best_plan = baseline_rounded
        best_key = (_l1_risky_deviation(best_plan), -sum(best_plan.values()))
        for cand in (candidate_top_up, candidate_seeded):
            cand_key = (_l1_risky_deviation(cand), -sum(cand.values()))
            if cand_key[0] < best_key[0] - 1e-6 or (
                abs(cand_key[0] - best_key[0]) <= 1e-6
                and cand_key[1] < best_key[1] - 1e-6
            ):
                best_plan = cand
                best_key = cand_key

        if best_plan != baseline_rounded:
            buy_allocations = best_plan
            used_concentrated_min_purchase = True

    fund_results = {}
    for code in codes:
        gross_buy = float(buy_allocations.get(code, 0.0))
        net_buy_holding = gross_buy / (1.0 + buy_fee_rates[code])
        executable_holding = post_sell_holdings[code] + net_buy_holding
        is_substitute_buy = code in substitute_codes and gross_buy > EXECUTION_EPSILON
        allocation_state = (
            "EXIT"
            if code in exits
            else "REBALANCE"
            if planned_sales.get(code, 0) > EXECUTION_EPSILON
            and sell_amounts[code] > EXECUTION_EPSILON
            else "RESERVE_REPAIR"
            if sell_amounts[code] > EXECUTION_EPSILON
            else "ACTIVE_SUBSTITUTE"
            if is_substitute_buy
            else "ACTIVE"
            if weights[code] > EXECUTION_EPSILON
            else "NO_NEW_BUY"
        )
        fund_results[code] = FundExecution(
            code=code,
            current_holding=current[code],
            target_holding=targets[code],
            executable_holding=executable_holding,
            allocation_state=allocation_state,
            gross_buy=gross_buy,
            gross_sell=sell_amounts[code],
            net_sell_proceeds=net_sell_proceeds[code],
            buy_fee_rate=buy_fee_rates[code],
            sell_fee_rate=sell_fee_rates[code],
            execution_role="substitute" if code in substitute_codes else "strategic",
            buy_source=(
                "limit_substitute"
                if is_substitute_buy
                else "target_gap"
                if gross_buy > EXECUTION_EPSILON
                else "none"
            ),
        )

    total_gross_buy = sum(item.gross_buy for item in fund_results.values())
    cash_after = cash_before + external_budget + reusable_sales - total_gross_buy
    pending_sale_proceeds = total_net_sell - reusable_sales
    reserve_repair_pending_proceeds = (
        min(pending_sale_proceeds, reserve_repair_net_sell)
        if not reuse_settled_sale_proceeds
        else 0.0
    )
    risk_free_after = risk_free_before - risk_free_sale
    risk_free_fee_cost = 0.0
    gross = 0.0
    risk_free_total_sold = risk_free_sale

    if can_manage_risk_free and cash_after < cash_target:
        redeem_amount = min(
            (cash_target - cash_after) / (1 - risk_free_sell_fee), risk_free_after
        )
        risk_free_after -= redeem_amount
        cash_after += redeem_amount * (1 - risk_free_sell_fee)
        risk_free_total_sold += redeem_amount
        total_gross_sell += redeem_amount
        total_net_sell += redeem_amount * (1 - risk_free_sell_fee)
    if target_has_risk_free and cash_after > cash_target:
        config = (investment_limits or {}).get("RiskFree")
        requested_rf = min(
            cash_after - cash_target,
            max(0.0, risk_free_target - risk_free_after) * (1 + risk_free_buy_fee),
        )
        gross = max_executable_period_buy(
            requested_rf,
            config,
            timestamp=timestamp,
            buy_fee_rate=risk_free_buy_fee,
            planned_purchase_days=planned_purchase_days,
            min_purchase_amount=minimum_purchase,
            amount_step=step,
        )
        net = gross / (1 + risk_free_buy_fee)
        risk_free_after += net
        cash_after -= gross
        risk_free_fee_cost += gross - net

    opening_wealth = (
        sum(current.values()) + risk_free_before + cash_before + external_budget
    )
    buy_fee_cost = sum(
        item.gross_buy - item.gross_buy / (1.0 + item.buy_fee_rate)
        for item in fund_results.values()
    )
    buy_fee_cost += risk_free_fee_cost
    sell_fee_cost = total_gross_sell - total_net_sell
    closing_wealth = (
        sum(item.executable_holding for item in fund_results.values())
        + risk_free_after
        + cash_after
        + pending_sale_proceeds
    )
    accounting_error = opening_wealth - buy_fee_cost - sell_fee_cost - closing_wealth
    if abs(accounting_error) > 1e-6:
        raise RuntimeError(
            f"monthly execution accounting invariant failed: {accounting_error}"
        )

    shortfall = max(0.0, cash_reserve - cash_after)
    initial_shortfall = max(0.0, cash_reserve - reserve_liquidity)
    if (
        cash_after < -EXECUTION_EPSILON
        or shortfall > initial_shortfall + EXECUTION_EPSILON
    ):
        raise RuntimeError("monthly execution violated available cash or reserve")
    diagnostics = allocation.diagnostics.to_dict()
    rounding_remainder = max(
        0.0, sum(allocation.gross_allocations.values()) - total_gross_buy
    )
    if used_concentrated_min_purchase:
        diagnostics["allocation_mode"] = "concentrated_min_purchase_fallback"
        risky_unspent_budget = max(0.0, max_cash_to_spend - total_gross_buy)
        diagnostics["risky_allocator_unspent_budget"] = risky_unspent_budget
    else:
        risky_unspent_budget = float(diagnostics["unspent_budget"]) + rounding_remainder
        diagnostics["risky_allocator_unspent_budget"] = risky_unspent_budget
        if rounding_remainder > EXECUTION_EPSILON:
            diagnostics["unspent_reason"] = "purchase_amount_constraints"

    spendable_account_budget = min(
        external_budget + available_existing_cash + reusable_sales,
        spendable_liquidity,
    )
    account_unspent_budget = max(
        0.0, spendable_account_budget - total_gross_buy - gross
    )
    diagnostics["account_unspent_budget"] = account_unspent_budget
    diagnostics["unspent_budget"] = account_unspent_budget
    if account_unspent_budget <= EXECUTION_EPSILON:
        diagnostics["unspent_reason"] = None
    elif used_concentrated_min_purchase and account_unspent_budget > EXECUTION_EPSILON:
        diagnostics["unspent_reason"] = "purchase_amount_constraints"
    diagnostics["constraint_residuals"] = {
        "accounting_error": accounting_error,
        "cash_reserve_shortfall": shortfall,
        "feasible": shortfall <= EXECUTION_EPSILON,
    }

    return ExecutionResult(
        funds=fund_results,
        total_gross_buy=total_gross_buy,
        total_gross_sell=total_gross_sell,
        total_net_sell_proceeds=total_net_sell,
        reused_sale_proceeds=reusable_sales,
        cash_after=cash_after,
        current_risk_free=risk_free_before,
        target_risk_free=risk_free_target,
        risk_free_after=risk_free_after,
        target_cash=cash_target,
        accounting_error=accounting_error,
        allocation_diagnostics=diagnostics,
        cash_reserve_shortfall=shortfall,
        pending_sale_proceeds=pending_sale_proceeds,
        reserve_repair_pending_proceeds=reserve_repair_pending_proceeds,
        risk_free_gross_buy=gross,
        risk_free_gross_sell=risk_free_total_sold,
        transaction_fees=buy_fee_cost + sell_fee_cost,
    )
