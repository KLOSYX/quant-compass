"""Shared accounting projection and delta calculation for recommendations and scenarios."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import inf, isfinite

from core.decision import DecisionInput, DecisionResult
from core.domain import calculate_exposure_metrics
from core.execution import FundExecution, net_buy, net_sale
from core.execution_optimizer import get_monthly_investment_limits

S1_POLICY_FIELDS = (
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
_FLOW_KEYS = (
    "code",
    "bucket",
    "gross_buy",
    "net_buy",
    "buy_fee",
    "gross_sell",
    "net_sale_proceeds",
    "sell_fee",
)
_DEV_ROW_KEYS = (
    "code",
    "bucket",
    "current_holding",
    "target_holding",
    "executable_holding",
    "executable_weight",
    "target_deviation",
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


def _flow(code, bucket, gb, nb, gs, ns):
    return {
        "code": code,
        "bucket": bucket,
        "gross_buy": gb,
        "net_buy": nb,
        "buy_fee": gb - nb,
        "gross_sell": gs,
        "net_sale_proceeds": ns,
        "sell_fee": gs - ns,
    }


def _row(code, bucket, cur, tgt, aft, wealth, *, gap=None, **extra):
    return {
        "code": code,
        "bucket": bucket,
        "current_holding": cur,
        "target_holding": tgt,
        "executable_holding": aft,
        "executable_weight": aft / wealth if wealth > 0 else 0.0,
        "gap": tgt - cur if gap is None else gap,
        "target_deviation": aft - tgt,
        **extra,
    }


def fund_display_values(
    fund: FundExecution, limit: float, reason: str | None, diag: Mapping[str, object]
) -> dict:
    gross_gap = max(0.0, fund.gap) * (1 + fund.buy_fee_rate)
    if fund.gap > 1e-9 and max(0.0, gross_gap - fund.gross_buy) > 1e-7 and not reason:
        if limit <= 1e-9:
            reason = "monthly_limit_zero"
        elif isfinite(limit) and fund.gross_buy + 1e-7 >= limit:
            reason = "monthly_limit_reached"
        elif diag.get("unspent_budget", 0.0) <= 1e-7:
            reason = "monthly_budget_exhausted"
        else:
            reason = str(diag.get("unspent_reason") or "allocation_priority")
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
        "monthly_buy_limit": limit if isfinite(limit) else None,
        "limit_applied": (
            fund.gap > 0
            and fund.allocation_state
            not in {"REBALANCE", "RESERVE_REPAIR", "EXIT", "ACTIVE_SUBSTITUTE"}
            and isfinite(limit)
            and gross_gap > limit + 1e-9
            and fund.gross_buy + 1e-9 >= limit
        ),
        "unspent_reason": reason,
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
            **{
                k: self.metrics[k]
                for k in ("rebalancing", "allocation_status", "fallback_used")
            },
            "rows": list(self.rows.values()),
        }


def _target_deviations(target, projected, context, shortfall):
    codes = tuple(
        dict.fromkeys([*target, *(c for c, v in projected.items() if abs(v) > 1e-9)])
    )
    individual = {c: projected.get(c, 0.0) - target.get(c, 0.0) for c in codes}
    sub_for = {
        c: g.primary_fund
        for g in context.substitution_groups
        for c in g.substitutes
        if c in individual and g.primary_fund in individual
    }
    by_prim: dict[str, list[str]] = {}
    for c, p in sub_for.items():
        by_prim.setdefault(p, []).append(c)
    groups = {
        c: sum(projected.get(m, 0.0) for m in (c, *by_prim.get(c, ())))
        - target.get(c, 0.0)
        for c in codes
        if c not in sub_for
    }
    return {
        "target_deviations": individual,
        "group_target_deviations": groups,
        "target_reached": all(abs(v) <= 0.01 for v in individual.values())
        and shortfall <= 0.01,
        "group_target_reached": all(abs(v) <= 0.01 for v in groups.values())
        and shortfall <= 0.01,
    }


def summarize_recommendation(
    decision_input: DecisionInput,
    result: DecisionResult,
    unique_fund_codes: Sequence[str],
    *,
    project_risk_free: bool,
    asset_categories: Mapping[str, str],
) -> RecommendationSummary:
    exe = result.execution_plan
    state, ctx, diag = (
        decision_input.portfolio_state,
        decision_input.execution_context,
        exe.allocation_diagnostics,
    )
    current = {c: v for c, v in state.holdings.items() if c != "RiskFree"}
    target = dict(result.target_allocation)
    cur_eq, tgt_eq = sum(current.values()), sum(target.values())
    rf_bal, tgt_rf = state.holdings.get("RiskFree", 0.0), exe.target_risk_free
    tgt_has_rf = (
        project_risk_free
        and decision_input.strategy_spec.target_weights.get("RiskFree", 0) > 0
    )
    display_rf = tgt_has_rf or (project_risk_free and rf_bal > 0)
    if display_rf and rf_bal > 0:
        current["RiskFree"] = rf_bal
    if tgt_has_rf and tgt_rf > 0:
        target["RiskFree"] = tgt_rf

    cur_wealth = cur_eq + rf_bal + state.cash + ctx.pending_sale_proceeds
    open_wealth = cur_wealth + ctx.monthly_budget
    projected = {c: f.executable_holding for c, f in exe.funds.items()}
    if project_risk_free:
        projected["RiskFree"] = exe.risk_free_after
    proj_wealth = sum(projected.values()) + exe.cash_after + exe.pending_sale_proceeds
    proj_exp = calculate_exposure_metrics(
        projected, total_wealth=proj_wealth, asset_categories=asset_categories
    )
    deviations = _target_deviations(target, projected, ctx, exe.cash_reserve_shortfall)

    limits = get_monthly_investment_limits(
        unique_fund_codes,
        ctx.investment_limits,
        ctx.business_date,
        planned_purchase_days=len(ctx.planned_purchase_dates)
        or ctx.planned_purchase_days,
    )
    reported = diag.get("unspent_reasons") or {}
    sub_owner = {
        s: g.primary_fund for g in ctx.substitution_groups for s in g.substitutes
    }
    display_funds, rows, flows = {}, {}, []
    for c in unique_fund_codes:
        f = exe.funds[c]
        disp = fund_display_values(
            f, limits.get(c, inf), str(reported[c]) if reported.get(c) else None, diag
        )
        if c in sub_owner:
            disp["exposure_owner"] = sub_owner[c]
        display_funds[c] = disp
        flow = {k: disp[k] for k in _FLOW_KEYS}
        flows.append(flow)
        rows[c] = {
            **_row(
                c,
                "Risk",
                f.current_holding,
                f.target_holding,
                f.executable_holding,
                proj_wealth,
            ),
            **flow,
        }

    if project_risk_free:
        rf_flow = _flow(
            "RiskFree",
            "RiskFree",
            exe.risk_free_gross_buy,
            net_buy(exe.risk_free_gross_buy, ctx.buy_fees.get("RiskFree", 0.0)),
            exe.risk_free_gross_sell,
            net_sale(exe.risk_free_gross_sell, ctx.sell_fees.get("RiskFree", 0.0)),
        )
        flows.append(rf_flow)
        rows["RiskFree"] = {
            **_row(
                "RiskFree",
                "RiskFree",
                exe.current_risk_free,
                tgt_rf,
                exe.risk_free_after,
                proj_wealth,
            ),
            **rf_flow,
        }
    rows["Cash"] = _row(
        "Cash",
        "Cash",
        state.cash,
        exe.target_cash,
        exe.cash_after,
        proj_wealth,
        change_amount=abs(exe.cash_after - state.cash),
    )
    new_pending = exe.total_net_sell_proceeds - exe.reused_sale_proceeds
    if exe.pending_sale_proceeds > 0 or ctx.pending_sale_proceeds > 0:
        rows["PendingCash"] = _row(
            "PendingCash",
            "PendingCash",
            float(ctx.pending_sale_proceeds),
            0.0,
            float(exe.pending_sale_proceeds),
            proj_wealth,
            gap=new_pending,
        )

    unspent, reb = diag.get("unspent_budget", 0.0), diag.get("rebalancing") or {}

    def _weight(val: float, base: float) -> float:
        return val / base if base > 0 else 0.0

    return RecommendationSummary(
        cash={
            "opening_cash": state.cash,
            "monthly_budget": ctx.monthly_budget,
            "available_existing_cash": ctx.available_existing_cash,
            "minimum_cash_reserve": ctx.minimum_cash_reserve,
            "target_cash": exe.target_cash,
            "cash_after": exe.cash_after,
            "cash_reserve_shortfall": exe.cash_reserve_shortfall,
            "gross_buy": exe.total_gross_buy + exe.risk_free_gross_buy,
            "unspent_amount": unspent,
            "unspent_destination": "Cash" if unspent > 0 else None,
            "unspent_reason": diag.get("unspent_reason"),
            "recheck_condition": "recheck_limits_settlement_or_next_contribution"
            if unspent > 0
            else None,
            "opening_wealth_with_contribution": open_wealth,
            "projected_total_wealth": proj_wealth,
        },
        fees={
            "buy_fees": sum(r["buy_fee"] for r in flows),
            "sell_fees": exe.total_gross_sell - exe.total_net_sell_proceeds,
            "transaction_fees": exe.transaction_fees,
            "rows": flows,
        },
        settlement={
            **{k: diag[k] for k in S1_POLICY_FIELDS if k in diag},
            "opening_pending": ctx.pending_sale_proceeds,
            "settled_sale_proceeds": exe.reused_sale_proceeds,
            "new_pending": new_pending,
            "pending_after": exe.pending_sale_proceeds,
            "condition": reb.get("condition")
            or (
                "recheck_after_confirmed_settlement"
                if exe.pending_sale_proceeds > 0
                else None
            ),
            "settlement_date": None,
            "conditional_buys_after_settlement": reb.get(
                "conditional_buys_after_settlement", {}
            ),
        },
        deviations={
            "rows": [{k: r[k] for k in _DEV_ROW_KEYS} for r in rows.values()],
            **deviations,
            "projected_category_exposures": proj_exp["category_exposures"],
        },
        common={
            "constraint_residuals": dict(result.constraint_residuals),
            "decision_readiness": result.decision_readiness,
            "warnings": list(result.warnings),
            "schedule_status": diag.get("schedule_status"),
            "planned_purchase_days": diag.get("planned_purchase_days"),
            "planning_period_days": diag.get("planning_period_days"),
        },
        display_funds=display_funds,
        projected_assets=projected,
        rows=rows,
        metrics={
            "rebalancing": reb,
            "allocation_status": diag.get("status"),
            "fallback_used": diag.get("fallback_used"),
            "display_risk_free": display_rf,
            "current_equity_value": cur_eq,
            "target_equity_value": tgt_eq,
            "target_equity_ratio": _weight(tgt_eq, open_wealth),
            "target_fund_ratio": _weight(tgt_eq + tgt_rf, open_wealth),
            "current_fund_ratio": _weight(cur_eq + rf_bal, cur_wealth),
            "actual_risk_ratio": _weight(cur_eq, cur_wealth),
            "residual_cash_ratio": _weight(exe.cash_after, proj_wealth),
            "gap": tgt_eq - cur_eq,
            "current_exposures": calculate_exposure_metrics(
                current, total_wealth=cur_wealth, asset_categories=asset_categories
            ),
            "target_exposures": calculate_exposure_metrics(
                target, total_wealth=open_wealth, asset_categories=asset_categories
            ),
        },
    )


def recommendation_delta(
    before: RecommendationSummary, after: RecommendationSummary
) -> dict:
    pg, ng = (
        before.deviations["group_target_deviations"],
        after.deviations["group_target_deviations"],
    )
    br, ar = before.common["constraint_residuals"], after.common["constraint_residuals"]
    return {
        "rows": [
            {
                "code": c,
                "bucket": (after.rows.get(c) or before.rows[c])["bucket"],
                **{
                    k: after.rows.get(c, {}).get(k, 0.0)
                    - before.rows.get(c, {}).get(k, 0.0)
                    for k in _DELTA_FIELDS
                },
            }
            for c in dict.fromkeys([*before.rows, *after.rows])
        ],
        "transaction_fees": after.fees["transaction_fees"]
        - before.fees["transaction_fees"],
        "cash_after": after.cash["cash_after"] - before.cash["cash_after"],
        "cash_reserve_shortfall": after.cash["cash_reserve_shortfall"]
        - before.cash["cash_reserve_shortfall"],
        "pending_after": after.settlement["pending_after"]
        - before.settlement["pending_after"],
        "group_target_deviations": {
            c: ng.get(c, 0.0) - pg.get(c, 0.0) for c in dict.fromkeys([*pg, *ng])
        },
        "constraint_residuals": {
            k: ({"before": v, "after": ar[k]} if isinstance(v, bool) else ar[k] - v)
            for k, v in br.items()
        },
        **{
            k: {"before": before.deviations[k], "after": after.deviations[k]}
            for k in ("target_reached", "group_target_reached")
        },
        "decision_readiness": {
            "before": before.common["decision_readiness"],
            "after": after.common["decision_readiness"],
        },
    }
