"""Shared accounting and projection for recommendations and same-cutoff scenarios."""

from dataclasses import dataclass
from math import inf, isfinite
from typing import Mapping, Sequence

from core.classification import calculate_exposure_metrics
from core.decision import DecisionInput, DecisionResult
from core.execution import FundExecution
from core.monthly_cash import net_buy, net_sale
from core.limits import get_monthly_investment_limits


def _weight(value: float, wealth: float) -> float:
    return value / wealth if wealth > 0 else 0.0


def _flow(code, bucket, gross_buy, net_buy, gross_sell, net_sale_proceeds):
    return {
        "code": code,
        "bucket": bucket,
        "gross_buy": gross_buy,
        "net_buy": net_buy,
        "buy_fee": gross_buy - net_buy,
        "gross_sell": gross_sell,
        "net_sale_proceeds": net_sale_proceeds,
        "sell_fee": gross_sell - net_sale_proceeds,
    }


def fund_display_values(
    fund: FundExecution,
    monthly_limit: float,
    unspent_reason: str | None,
    diagnostics: Mapping[str, object],
) -> dict:
    """Use the original recommendation's row-level limit and allocation semantics."""
    gross_gap = max(0.0, fund.gap) * (1 + fund.buy_fee_rate)
    if (
        fund.gap > 1e-9
        and max(0.0, gross_gap - fund.gross_buy) > 1e-7
        and not unspent_reason
    ):
        if monthly_limit <= 1e-9:
            unspent_reason = "monthly_limit_zero"
        elif isfinite(monthly_limit) and fund.gross_buy + 1e-7 >= monthly_limit:
            unspent_reason = "monthly_limit_reached"
        elif diagnostics.get("unspent_budget", 0.0) <= 1e-7:
            unspent_reason = "monthly_budget_exhausted"
        else:
            unspent_reason = str(
                diagnostics.get("unspent_reason") or "allocation_priority"
            )
    return {
        **_flow(
            fund.code,
            "Risk",
            fund.gross_buy,
            net_buy(fund.gross_buy, fund.buy_fee_rate),
            fund.gross_sell,
            fund.net_sell_proceeds,
        ),
        "gap": fund.gap,
        "amount": fund.gross_sell if fund.action == "Sell" else fund.gross_buy,
        "monthly_buy_limit": monthly_limit if isfinite(monthly_limit) else None,
        "limit_applied": (
            fund.gap > 0
            and fund.allocation_state
            not in {"REBALANCE", "RESERVE_REPAIR", "EXIT", "ACTIVE_SUBSTITUTE"}
            and isfinite(monthly_limit)
            and gross_gap > monthly_limit + 1e-9
            and fund.gross_buy + 1e-9 >= monthly_limit
        ),
        "unspent_reason": unspent_reason,
    }


@dataclass(frozen=True)
class RecommendationSummary:
    cash: dict
    fees: dict
    settlement: dict
    deviations: dict
    common: dict
    display_funds: dict[str, dict]
    projected_assets: dict[str, float]
    rows: dict[str, dict]
    metrics: dict

    def reconciliation(self) -> dict:
        return {
            "cash": self.cash,
            "fees": self.fees,
            "settlement": self.settlement,
            "deviations": self.deviations,
            **self.common,
        }

    def scenario_projection(self) -> dict:
        return {
            **self.reconciliation(),
            "rebalancing": self.metrics["rebalancing"],
            "allocation_status": self.metrics["allocation_status"],
            "fallback_used": self.metrics["fallback_used"],
            "rows": list(self.rows.values()),
        }


def _target_deviations(target, projected, context, shortfall):
    codes = tuple(
        dict.fromkeys(
            [*target, *(code for code, value in projected.items() if abs(value) > 1e-9)]
        )
    )
    individual = {
        code: projected.get(code, 0.0) - target.get(code, 0.0) for code in codes
    }
    substitute_for = {
        code: group.primary_fund
        for group in context.substitution_groups
        for code in group.substitutes
        if code in individual and group.primary_fund in individual
    }
    members_by_primary = {}
    for code, primary in substitute_for.items():
        members_by_primary.setdefault(primary, []).append(code)
    groups = {
        code: sum(
            projected.get(member, 0.0)
            for member in (code, *members_by_primary.get(code, ()))
        )
        - target.get(code, 0.0)
        for code in codes
        if code not in substitute_for
    }
    return {
        "target_deviations": individual,
        "group_target_deviations": groups,
        "target_reached": all(abs(value) <= 0.01 for value in individual.values())
        and shortfall <= 0.01,
        "group_target_reached": all(abs(value) <= 0.01 for value in groups.values())
        and shortfall <= 0.01,
    }


def _holding_row(
    code, bucket, current, target, after, wealth, *, gap=None, deviation=None
):
    return {
        "code": code,
        "bucket": bucket,
        "current_holding": current,
        "target_holding": target,
        "executable_holding": after,
        "executable_weight": _weight(after, wealth),
        "gap": target - current if gap is None else gap,
        "target_deviation": after - target if deviation is None else deviation,
    }


def summarize_recommendation(
    decision_input: DecisionInput,
    result: DecisionResult,
    unique_fund_codes: Sequence[str],
    *,
    project_risk_free: bool,
    asset_categories: Mapping[str, str],
) -> RecommendationSummary:
    execution = result.execution_plan
    state = decision_input.portfolio_state
    context = decision_input.execution_context
    diagnostics = execution.allocation_diagnostics
    current = {
        code: value for code, value in state.holdings.items() if code != "RiskFree"
    }
    target = dict(result.target_allocation)
    current_equity_value = sum(current.values())
    target_equity_value = sum(target.values())
    risk_free_balance = state.holdings.get("RiskFree", 0.0)
    target_risk_free = execution.target_risk_free
    target_has_risk_free = (
        project_risk_free
        and decision_input.strategy_spec.target_weights.get("RiskFree", 0) > 0
    )
    display_risk_free = target_has_risk_free or (
        project_risk_free and risk_free_balance > 0
    )
    if display_risk_free and risk_free_balance > 0:
        current["RiskFree"] = risk_free_balance
    if target_has_risk_free and target_risk_free > 0:
        target["RiskFree"] = target_risk_free
    current_wealth = (
        current_equity_value
        + risk_free_balance
        + state.cash
        + context.pending_sale_proceeds
    )
    opening_wealth = (
        current_equity_value
        + risk_free_balance
        + state.cash
        + context.monthly_budget
        + context.pending_sale_proceeds
    )
    projected = {
        code: fund.executable_holding for code, fund in execution.funds.items()
    }
    if project_risk_free:
        projected["RiskFree"] = execution.risk_free_after
    projected_wealth = (
        sum(projected.values()) + execution.cash_after + execution.pending_sale_proceeds
    )
    projected_exposure = calculate_exposure_metrics(
        projected, total_wealth=projected_wealth, asset_categories=asset_categories
    )
    deviations = _target_deviations(
        target, projected, context, execution.cash_reserve_shortfall
    )
    limits = get_monthly_investment_limits(
        unique_fund_codes,
        context.investment_limits,
        context.business_date,
        planned_purchase_days=len(context.planned_purchase_dates)
        or context.planned_purchase_days,
    )
    reported_reasons = diagnostics.get("unspent_reasons") or {}
    display_funds = {
        code: fund_display_values(
            execution.funds[code],
            limits.get(code, inf),
            str(reported_reasons[code]) if reported_reasons.get(code) else None,
            diagnostics,
        )
        for code in unique_fund_codes
    }
    for group in context.substitution_groups:
        for sub in group.substitutes:
            if sub in display_funds:
                display_funds[sub]["exposure_owner"] = group.primary_fund
    rows = {}
    flows = []
    for code, display in display_funds.items():
        fund = execution.funds[code]
        flow = _flow(
            code,
            "Risk",
            display["gross_buy"],
            display["net_buy"],
            display["gross_sell"],
            display["net_sale_proceeds"],
        )
        flows.append(flow)
        rows[code] = {
            **_holding_row(
                code,
                "Risk",
                fund.current_holding,
                fund.target_holding,
                fund.executable_holding,
                projected_wealth,
            ),
            **flow,
        }
    if project_risk_free:
        gross_buy = execution.risk_free_gross_buy
        gross_sell = execution.risk_free_gross_sell
        flow = _flow(
            "RiskFree",
            "RiskFree",
            gross_buy,
            net_buy(gross_buy, context.buy_fees.get("RiskFree", 0.0)),
            gross_sell,
            net_sale(gross_sell, context.sell_fees.get("RiskFree", 0.0)),
        )
        flows.append(flow)
        rows["RiskFree"] = {
            **_holding_row(
                "RiskFree",
                "RiskFree",
                execution.current_risk_free,
                target_risk_free,
                execution.risk_free_after,
                projected_wealth,
            ),
            **flow,
        }
    rows["Cash"] = {
        **_holding_row(
            "Cash",
            "Cash",
            state.cash,
            execution.target_cash,
            execution.cash_after,
            projected_wealth,
        ),
        "change_amount": abs(execution.cash_after - state.cash),
    }
    new_pending = execution.total_net_sell_proceeds - execution.reused_sale_proceeds
    if execution.pending_sale_proceeds > 0 or context.pending_sale_proceeds > 0:
        rows["PendingCash"] = _holding_row(
            "PendingCash",
            "PendingCash",
            float(context.pending_sale_proceeds),
            0.0,
            float(execution.pending_sale_proceeds),
            projected_wealth,
            gap=new_pending,
        )
    gross_buy = execution.total_gross_buy + execution.risk_free_gross_buy
    unspent = diagnostics.get("unspent_budget", 0.0)
    rebalancing = diagnostics.get("rebalancing") or {}
    recheck = "recheck_limits_settlement_or_next_contribution"
    cash = {
        "opening_cash": state.cash,
        "monthly_budget": context.monthly_budget,
        "available_existing_cash": context.available_existing_cash,
        "minimum_cash_reserve": context.minimum_cash_reserve,
        "target_cash": execution.target_cash,
        "cash_after": execution.cash_after,
        "cash_reserve_shortfall": execution.cash_reserve_shortfall,
        "gross_buy": gross_buy,
        "unspent_amount": unspent,
        "unspent_destination": "Cash" if unspent > 0 else None,
        "unspent_reason": diagnostics.get("unspent_reason"),
        "recheck_condition": recheck if unspent > 0 else None,
        "opening_wealth_with_contribution": opening_wealth,
        "projected_total_wealth": projected_wealth,
    }
    return RecommendationSummary(
        cash=cash,
        fees={
            "buy_fees": sum(row["buy_fee"] for row in flows),
            "sell_fees": execution.total_gross_sell - execution.total_net_sell_proceeds,
            "transaction_fees": execution.transaction_fees,
            "rows": flows,
        },
        settlement={
            **{
                key: diagnostics[key]
                for key in (
                    "sale_decisions",
                    "return_adjustment_advisory",
                    "risk_sale_analysis",
                    "policy_version",
                    "carry_confirmed",
                    "carry_warning",
                    "investment_capital",
                    "authorized_budget",
                    "carry_cash",
                    "pending_investment_proceeds",
                    "pending_reserve_proceeds",
                    "remaining_repair_shortfall",
                )
                if key in diagnostics
            },
            "opening_pending": context.pending_sale_proceeds,
            "settled_sale_proceeds": execution.reused_sale_proceeds,
            "new_pending": new_pending,
            "pending_after": execution.pending_sale_proceeds,
            "condition": rebalancing.get("condition")
            or (
                "recheck_after_confirmed_settlement"
                if execution.pending_sale_proceeds > 0
                else None
            ),
            "settlement_date": None,
            "conditional_buys_after_settlement": rebalancing.get(
                "conditional_buys_after_settlement", {}
            ),
        },
        deviations={
            "rows": [
                {
                    key: row[key]
                    for key in (
                        "code",
                        "bucket",
                        "current_holding",
                        "target_holding",
                        "executable_holding",
                        "executable_weight",
                        "target_deviation",
                    )
                }
                for row in rows.values()
            ],
            **deviations,
            "projected_category_exposures": projected_exposure["category_exposures"],
        },
        common={
            "constraint_residuals": dict(result.constraint_residuals),
            "decision_readiness": result.decision_readiness,
            "warnings": list(result.warnings),
            "schedule_status": diagnostics.get("schedule_status"),
            "planned_purchase_days": diagnostics.get("planned_purchase_days"),
            "planning_period_days": diagnostics.get("planning_period_days"),
        },
        display_funds=display_funds,
        projected_assets=projected,
        rows=rows,
        metrics={
            "rebalancing": rebalancing,
            "allocation_status": diagnostics.get("status"),
            "fallback_used": diagnostics.get("fallback_used"),
            "display_risk_free": display_risk_free,
            "current_equity_value": current_equity_value,
            "target_equity_value": target_equity_value,
            "target_equity_ratio": _weight(target_equity_value, opening_wealth),
            "target_fund_ratio": _weight(
                target_equity_value + target_risk_free, opening_wealth
            ),
            "current_fund_ratio": _weight(
                current_equity_value + risk_free_balance, current_wealth
            ),
            "actual_risk_ratio": _weight(current_equity_value, current_wealth),
            "residual_cash_ratio": _weight(execution.cash_after, projected_wealth),
            "gap": target_equity_value - current_equity_value,
            "current_exposures": calculate_exposure_metrics(
                current, total_wealth=current_wealth, asset_categories=asset_categories
            ),
            "target_exposures": calculate_exposure_metrics(
                target, total_wealth=opening_wealth, asset_categories=asset_categories
            ),
        },
    )


_DELTA_FIELDS = (
    "gross_buy",
    "gross_sell",
    "net_buy",
    "buy_fee",
    "sell_fee",
    "executable_holding",
    "executable_weight",
    "target_deviation",
)


def recommendation_delta(
    before: RecommendationSummary, after: RecommendationSummary
) -> dict:
    rows = []
    for code in dict.fromkeys([*before.rows, *after.rows]):
        baseline = before.rows.get(code, {})
        scenario = after.rows.get(code, {})
        rows.append(
            {
                "code": code,
                "bucket": (scenario or baseline)["bucket"],
                **{
                    key: scenario.get(key, 0.0) - baseline.get(key, 0.0)
                    for key in _DELTA_FIELDS
                },
            }
        )
    previous_groups = before.deviations["group_target_deviations"]
    next_groups = after.deviations["group_target_deviations"]
    before_residuals = before.common["constraint_residuals"]
    after_residuals = after.common["constraint_residuals"]
    return {
        "rows": rows,
        "transaction_fees": after.fees["transaction_fees"]
        - before.fees["transaction_fees"],
        "cash_after": after.cash["cash_after"] - before.cash["cash_after"],
        "cash_reserve_shortfall": after.cash["cash_reserve_shortfall"]
        - before.cash["cash_reserve_shortfall"],
        "pending_after": after.settlement["pending_after"]
        - before.settlement["pending_after"],
        "group_target_deviations": {
            code: next_groups.get(code, 0.0) - previous_groups.get(code, 0.0)
            for code in dict.fromkeys([*previous_groups, *next_groups])
        },
        "constraint_residuals": {
            key: {"before": value, "after": after_residuals[key]}
            if isinstance(value, bool)
            else after_residuals[key] - value
            for key, value in before_residuals.items()
        },
        **{
            key: {"before": before.deviations[key], "after": after.deviations[key]}
            for key in ("target_reached", "group_target_reached")
        },
        "decision_readiness": {
            "before": before.common["decision_readiness"],
            "after": after.common["decision_readiness"],
        },
    }
