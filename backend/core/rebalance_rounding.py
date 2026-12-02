"""Execution-lattice allocation and post-settlement rebalance verification."""

from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR
from typing import TYPE_CHECKING, Mapping

if TYPE_CHECKING:
    from core.execution import ExecutionResult

EXECUTION_EPSILON = 1e-9

MAX_ROUNDED_SALE_SEARCH_ITERATIONS = 8


def _remaining_stage2_limits(
    investment_limits: Mapping[str, object],
    stage1_execution: ExecutionResult,
    *,
    pending_sell_amounts: Mapping[str, float],
    exit_fund_codes: tuple[str, ...] = (),
) -> dict[str, dict[str, object]]:
    """Preserve daily/monthly limits after locking Stage 1 immediate orders."""
    remaining: dict[str, dict[str, object]] = {}
    exit_set = {str(code) for code in exit_fund_codes}
    all_codes = [*stage1_execution.funds.keys(), "RiskFree"]
    for code in all_codes:
        stage1_sold = (
            stage1_execution.risk_free_gross_sell
            if code == "RiskFree"
            else stage1_execution.funds[code].gross_sell
        )
        if (
            code in exit_set
            or stage1_sold > EXECUTION_EPSILON
            or float(pending_sell_amounts.get(code, 0.0)) > EXECUTION_EPSILON
        ):
            remaining[code] = {
                "monthly_limit": 0.0,
                "limit_basis": "gross_cash_out",
            }
            continue
        config = investment_limits.get(code)
        if config is None:
            continue
        config_dict = (
            config.model_dump() if hasattr(config, "model_dump") else dict(config)
        )
        stage1_buy = (
            stage1_execution.risk_free_gross_buy
            if code == "RiskFree"
            else stage1_execution.funds[code].gross_buy
        )
        config_dict["prior_gross_buy"] = (
            float(config_dict.get("prior_gross_buy", 0.0)) + stage1_buy
        )
        remaining[code] = config_dict
    return remaining


def _l1_target_deviation(
    holdings_by_code: Mapping[str, float],
    all_targets: Mapping[str, float],
    total_fees: float,
    substitute_for: Mapping[str, str] | None = None,
) -> float:
    capital = sum(all_targets.values())
    if capital <= EXECUTION_EPSILON:
        return 0.0
    adjusted_capital = max(0.0, capital - total_fees)
    sub_map = {
        str(sub): str(primary)
        for sub, primary in (substitute_for or {}).items()
        if str(sub) in all_targets
        and str(primary) in all_targets
        and str(sub) != str(primary)
    }
    subs_by_primary: dict[str, list[str]] = {}
    for sub, primary in sub_map.items():
        subs_by_primary.setdefault(primary, []).append(sub)

    return float(
        sum(
            abs(
                sum(
                    holdings_by_code.get(member, 0.0)
                    for member in (code, *subs_by_primary.get(code, ()))
                )
                - (target / capital) * adjusted_capital
            )
            for code, target in all_targets.items()
            if code not in sub_map
        )
    )


def trim_sales_to_target_net(
    sales: Mapping[str, float],
    *,
    target_net: float,
    sell_fees: Mapping[str, float],
) -> dict[str, float]:
    """Scale down candidate sales from highest sell-fee legs first to fit target_net."""
    if target_net <= EXECUTION_EPSILON:
        return {}
    keep_order = sorted(
        sales.keys(),
        key=lambda code: (float(sell_fees.get(code, 0.0)), code),
    )
    remaining_net = Decimal(str(target_net))
    cent = Decimal("0.01")
    trimmed: dict[str, float] = {}
    for code in keep_order:
        if remaining_net <= 0:
            break
        net_rate = 1 - Decimal(str(sell_fees.get(code, 0)))
        gross = min(Decimal(str(sales[code])), remaining_net / net_rate).quantize(
            cent, rounding=ROUND_FLOOR
        )
        if gross >= cent:
            trimmed[code] = float(gross)
            remaining_net -= gross * net_rate
    return trimmed


def _minimum_sales_funding(sales, purchase_total, fees):
    trimmed = trim_sales_to_target_net(sales, target_net=purchase_total, sell_fees=fees)
    net = sum(amount * (1 - fees.get(code, 0)) for code, amount in trimmed.items())
    if net + EXECUTION_EPSILON >= purchase_total:
        return trimmed
    # The floor can underfund an already verified purchase. Restore one
    # redeemable cent, then verify both stages again with the smaller sales.
    for code in sorted(sales, key=lambda c: (fees.get(c, 0), c)):
        raised = round(trimmed.get(code, 0.0) + 0.01, 2)
        if raised <= sales[code]:
            trimmed[code] = raised
            break
    return trimmed


def _evaluate_two_stage_rebalance(
    candidate_sales: Mapping[str, float],
    *,
    execute,
    execution_kwargs: Mapping[str, object],
    all_targets: Mapping[str, float],
    pending_sell_amounts: Mapping[str, float],
    exit_fund_codes: tuple[str, ...] = (),
):
    """Fix Stage 1 immediate orders, then independently verify Stage 2 conditional buys."""
    unsettled = execute(
        **{
            **execution_kwargs,
            "planned_sales": candidate_sales,
            "reuse_settled_sale_proceeds": False,
        }
    )
    net_proceeds = float(unsettled.pending_sale_proceeds)
    if net_proceeds <= EXECUTION_EPSILON:
        return unsettled, 0.0, {}, {}, float(unsettled.transaction_fees), "standard"

    stage1_holdings = {
        code: float(item.executable_holding) for code, item in unsettled.funds.items()
    }
    remaining_limits = _remaining_stage2_limits(
        execution_kwargs.get("investment_limits") or {},
        unsettled,
        pending_sell_amounts=pending_sell_amounts,
        exit_fund_codes=exit_fund_codes,
    )
    conditional_stage = execute(
        **{
            **execution_kwargs,
            "current_holdings": stage1_holdings,
            "current_risk_free": unsettled.risk_free_after,
            "current_cash": 0.0,
            "monthly_budget": net_proceeds,
            "available_existing_cash": 0.0,
            "minimum_cash_reserve": 0.0,
            "target_cash": 0.0,
            "exit_fund_codes": (),
            "reuse_settled_sale_proceeds": False,
            "repair_cash_reserve": False,
            "planned_sales": {},
            "investment_limits": remaining_limits,
            "existing_pending_proceeds": 0.0,
        }
    )
    conditional_buys = {
        code: float(item.gross_buy)
        for code, item in conditional_stage.funds.items()
        if item.gross_buy > EXECUTION_EPSILON
    }
    if conditional_stage.risk_free_gross_buy > EXECUTION_EPSILON:
        conditional_buys["RiskFree"] = float(conditional_stage.risk_free_gross_buy)
    sale_funded_buys = float(
        conditional_stage.total_gross_buy + conditional_stage.risk_free_gross_buy
    )
    final_holdings = {
        code: float(item.executable_holding)
        for code, item in conditional_stage.funds.items()
    }
    if "RiskFree" in all_targets:
        final_holdings["RiskFree"] = float(conditional_stage.risk_free_after)
    total_fees = float(unsettled.transaction_fees + conditional_stage.transaction_fees)
    allocation_mode = str(
        conditional_stage.allocation_diagnostics.get("allocation_mode", "standard")
    )
    return (
        unsettled,
        sale_funded_buys,
        conditional_buys,
        final_holdings,
        total_fees,
        allocation_mode,
    )


def finalize_rounded_rebalance(
    execution,
    sales,
    rebalance,
    *,
    execute,
    values,
    all_targets,
    execution_kwargs,
    substitute_for,
):
    """Verify an executable conditional purchase and strictly improved post-fee tracking."""
    baseline_l1 = _l1_target_deviation(
        values,
        all_targets,
        execution.transaction_fees,
        substitute_for=substitute_for,
    )
    candidate_sales = dict(sales)
    for iteration in range(MAX_ROUNDED_SALE_SEARCH_ITERATIONS + 1):
        (
            unsettled,
            sale_funded_buys,
            conditional_buys,
            final_holdings,
            total_fees,
            allocation_mode,
        ) = _evaluate_two_stage_rebalance(
            candidate_sales,
            execute=execute,
            execution_kwargs=execution_kwargs,
            all_targets=all_targets,
            pending_sell_amounts=execution_kwargs["pending_sell_amounts"],
            exit_fund_codes=execution_kwargs["exit_fund_codes"],
        )
        if sale_funded_buys <= EXECUTION_EPSILON:
            final_status = "rounded_purchase_capacity_insufficient"
            break
        dust = unsettled.pending_sale_proceeds - sale_funded_buys
        trimmed_sales = candidate_sales
        if dust > min(0.01, execution_kwargs["amount_step"]) + EXECUTION_EPSILON:
            trimmed_sales = _minimum_sales_funding(
                candidate_sales, sale_funded_buys, execution_kwargs["sell_fees"]
            )
        if trimmed_sales == candidate_sales and dust <= 0.01 + EXECUTION_EPSILON:
            final_l1 = _l1_target_deviation(
                final_holdings,
                all_targets,
                total_fees,
                substitute_for=substitute_for,
            )
            if final_l1 >= baseline_l1 - 1e-6:
                final_status = "no_post_fee_tracking_improvement"
                break
            rebalance.update(
                status="rebalance_planned",
                conditional_buys_after_settlement=conditional_buys,
                condition="卖出净款实际到账后，更新持仓和可用现金，重新核验购买日期、资格与剩余额度",
            )
            if allocation_mode != "standard":
                rebalance["conditional_allocation_mode"] = allocation_mode
            return unsettled
        if iteration >= MAX_ROUNDED_SALE_SEARCH_ITERATIONS:
            final_status = "rounded_sale_search_limit_reached"
            break
        if not trimmed_sales:
            final_status = "rounded_purchase_capacity_insufficient"
            break
        if trimmed_sales == candidate_sales:
            final_status = "rounded_sale_search_limit_reached"
            break
        candidate_sales = trimmed_sales

    rebalance["status"] = final_status
    return execution


def distribute_step_rounding_remainder(
    proposed,
    *,
    executable,
    max_cash_to_spend,
    aggregate_net_gap,
    fees,
    group_gap,
    substitute_for,
    amount_step,
    min_purchase_amount,
):
    """Round legal orders then redistribute pooled fractional units to eligible receivers."""
    rounded = {code: executable(code, amount) for code, amount in proposed.items()}
    if min_purchase_amount > 0 and any(
        amount > EXECUTION_EPSILON and rounded[c] == 0 for c, amount in proposed.items()
    ):
        # Let the executor compare concentrated orders and minimum-order seeding.
        return rounded
    cash = min(max_cash_to_spend, sum(proposed.values())) - sum(rounded.values())
    net_gap = aggregate_net_gap - sum(
        amount / (1 + fees[c]) for c, amount in rounded.items()
    )
    # Keep the optimizer's substitute receiving envelope: strategic top-ups can use
    # the group's remaining gap, substitute top-ups share only its approved sub-budget.
    sub_room = {}
    owners = substitute_for or {}
    for code, owner in owners.items():
        sub_room[owner] = sub_room.get(owner, 0.0) + (
            proposed.get(code, 0) - rounded.get(code, 0)
        ) / (1 + fees[code])
    ranking = sorted(
        (c for c in proposed if proposed[c] > 0),
        key=lambda c: (
            -(proposed[c] - rounded[c]),
            -group_gap(owners.get(c, c), rounded),
            c,
        ),
    )
    for max_add in (amount_step, float("inf")):
        if max_add > amount_step:
            ranking.sort(key=lambda c: -group_gap(owners.get(c, c), rounded))
        for code in ranking:
            if cash + EXECUTION_EPSILON < amount_step:
                return rounded
            owner = owners.get(code, code)
            room = min(group_gap(owner, rounded), net_gap)
            if owner != code:
                room = min(room, sub_room[owner])
            add = min(cash, room * (1 + fees[code]))
            if add + EXECUTION_EPSILON < amount_step:
                continue
            legal = executable(code, rounded[code] + min(max_add, add))
            delta = legal - rounded[code]
            if delta <= 0:
                continue
            rounded[code] = legal
            cash -= delta
            net_delta = delta / (1 + fees[code])
            net_gap -= net_delta
            if owner != code:
                sub_room[owner] -= net_delta
    return rounded
