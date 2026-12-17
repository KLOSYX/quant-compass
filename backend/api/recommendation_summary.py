"""Adapt the deterministic summary to the existing recommendation response."""

from api.presentation import (
    _unspent_reason_label,
    build_fund_advice,
    finalize_fund_advice,
)
from core.decision import DecisionResult
from core.recommendation_summary import RecommendationSummary


def recommendation_response_fields(
    result: DecisionResult, summary: RecommendationSummary, fund_names: dict
) -> dict:
    execution = result.execution_plan
    allocation = dict(execution.allocation_diagnostics)
    allocation["unspent_reason_labels"] = {
        str(code): _unspent_reason_label(str(reason))
        for code, reason in (allocation.get("unspent_reasons") or {}).items()
        if reason
    }
    allocation["unspent_reason_label"] = _unspent_reason_label(
        allocation.get("unspent_reason")
    )
    metrics = summary.metrics
    cash = summary.cash
    advice = build_fund_advice(
        execution,
        summary.display_funds,
        fund_names,
        {},
        {},
        allocation,
        calculated_rows=summary.display_funds,
    )
    return {
        "projected_category_exposures": summary.deviations[
            "projected_category_exposures"
        ],
        "projected_total_wealth": cash["projected_total_wealth"],
        "projected_cash": cash["cash_after"],
        "rebalancing": allocation.get("rebalancing"),
        **{
            k: allocation[k]
            for k in (
                "policy_version",
                "sale_decisions",
                "risk_sale_analysis",
                "return_adjustment_advisory",
                "authorized_budget",
                "carry_cash",
                "carry_confirmed",
                "carry_warning",
                "investment_capital",
                "pending_investment_proceeds",
                "pending_reserve_proceeds",
                "remaining_repair_shortfall",
            )
            if k in allocation
        },
        **{
            key: metrics[key]
            for key in (
                "target_fund_ratio",
                "target_equity_ratio",
                "residual_cash_ratio",
                "actual_risk_ratio",
                "current_fund_ratio",
                "current_equity_value",
                "target_equity_value",
                "gap",
            )
        },
        "final_non_riskfree_fund_ratio": metrics["target_equity_ratio"],
        "cash_reserve_shortfall": cash["cash_reserve_shortfall"],
        **{
            key: summary.deviations[key]
            for key in (
                "target_reached",
                "target_deviations",
                "group_target_reached",
                "group_target_deviations",
            )
        },
        **{
            f"{period}_{key}": value
            for period in ("target", "current")
            for key, value in metrics[f"{period}_exposures"].items()
        },
        "current_risk_free_value": execution.current_risk_free,
        "current_cash": cash["opening_cash"],
        "target_risk_free_value": execution.target_risk_free,
        "target_cash_value": cash["target_cash"],
        "recommended_monthly_investment": cash["gross_buy"],
        "execution_allocation": allocation,
        "total_sell_net_proceeds": execution.total_net_sell_proceeds,
        "reused_sale_proceeds": execution.reused_sale_proceeds,
        "monthly_budget": cash["monthly_budget"],
        "pending_sale_proceeds": summary.settlement["pending_after"],
        "transaction_fees": summary.fees["transaction_fees"],
        "fund_advice": finalize_fund_advice(advice, summary),
    }
