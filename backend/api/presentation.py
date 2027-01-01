"""Recommendation presentation, labels, and response adaptation."""

from math import inf

from core.decision import DecisionResult
from core.recommendation_summary import (
    S1_POLICY_FIELDS,
    RecommendationSummary,
    fund_display_values,
)

_UNSPENT_REASON_LABELS = {
    "monthly_limit_zero": "申购限额为0，本月无法买入",
    "monthly_limit_reached": "已达到本月申购限额",
    "monthly_budget_exhausted": "月度 DCA 预算已分配完",
    "investment_limits_blocked": "所有正向目标缺口均受申购限额约束",
    "purchase_amount_constraints": "按申购起点和金额步长调整，零头留在现金，下次投入时重新计算",
    "no_eligible_substitute": "主基金限购且没有可用替代基金",
    "aggregate_target_reached": "组合目标缺口已填满",
    "optimizer_preferred_cash": "跟踪优化器选择保留现金",
    "allocation_fallback": "执行优化器不可用，已按比例和限额分配",
    "allocation_priority": "预算已优先分配给其他低配基金",
    "no_positive_target_capacity": "没有可继续买入的正向目标缺口",
}
_DEFERRED_HOLD_LABELS = {
    "carry_unconfirmed": "尚未确认本期现金结转，暂缓普通减仓",
    "awaiting_existing_orders": "已有在途订单，待结算后重新评估再平衡",
    "cash_repair_or_exit_first": "现金储备修复或退出安排优先，本月暂缓普通再平衡",
    "no_allocatable_capital": "没有可配置资本，本月暂缓普通再平衡",
}
_REBALANCE_BLOCKS = {
    "no_risk_sale": "本月未找到符合条件且能降低波动的卖单",
    "insufficient_history": "缺少连续24个月的共同收益记录，暂缓风险卖出",
    "purchase_capacity_or_redemption_limited": "已触发再平衡，受申购承接额度或可赎回金额限制，本月无法生成卖单",
    "rounded_purchase_capacity_insufficient": "已触发再平衡，按步长和起购额取整后没有足够的可执行买单承接卖款",
    "rounded_sale_search_limit_reached": "已触发再平衡，取整搜索未找到可验证的卖单",
    "no_post_fee_tracking_improvement": "已触发再平衡，计入费用后交易未改善配置偏差，保留持仓",
    "solver_fallback": "已触发再平衡，求解失败，本月保留新增资金安排",
    "solver_residual_failed": "已触发再平衡，求解结果未通过约束核验，本月保留新增资金安排",
}
_ACCOUNT_ROW_KEYS = (
    "code",
    "current_holding",
    "target_holding",
    "executable_holding",
    "executable_weight",
    "gap",
)


def _overweight_hold_reason(rebalance, owner):
    status = rebalance.get("status")
    if status == "disabled":
        return "hold_rebalance_disabled", "仅使用新增资金，本月已关闭普通再平衡卖出"
    if rebalance.get("policy_decision") == "deferred_by_priority":
        return f"hold_{status}", _DEFERRED_HOLD_LABELS[status]
    if owner not in rebalance.get("triggered_exposures", ()):
        return (
            "hold_within_overweight_band",
            "新增资金分配后，该敞口未超过卖出触发线，继续持有",
        )
    if status in _REBALANCE_BLOCKS:
        return f"hold_planner_{status}", _REBALANCE_BLOCKS[status]
    return "hold_planner_triggered_generic", "该敞口已触发再平衡，本标的本月维持持有"


def _unspent_label(reason: str | None) -> str | None:
    return _UNSPENT_REASON_LABELS.get(reason, reason) if reason else None


def build_fund_advice(
    execution,
    unique_fund_codes,
    fund_names,
    fund_monthly_limits,
    allocation_unspent_reasons,
    allocation_diagnostics,
    *,
    calculated_rows=None,
    summary_rows=None,
):
    advice = []
    reb = allocation_diagnostics.get("rebalancing") or {}
    for code in unique_fund_codes:
        fe = execution.funds[code]
        disp = (
            calculated_rows[code]
            if calculated_rows is not None
            else fund_display_values(
                fe,
                fund_monthly_limits.get(code, inf),
                allocation_unspent_reasons.get(code),
                allocation_diagnostics,
            )
        )
        gap, state, action, amt = (
            disp["gap"],
            fe.allocation_state,
            fe.action,
            disp["amount"],
        )
        u_reason, lim_app = disp["unspent_reason"], disp["limit_applied"]
        u_label = _unspent_label(u_reason)
        reason, reason_code = "持有", None

        if state == "REBALANCE":
            reason = f"超配且组合历史波动高于目标，卖出降低波动。预计费用 {disp['sell_fee']:.2f} 元。下期到账并授权后再安排"
        elif state == "RESERVE_REPAIR":
            reason = f"卖出部分持仓补足现金储备，按配置费率估算费用 {disp['sell_fee']:.2f} 元；到账前不计入可用现金"
        elif state == "EXIT":
            reason = (
                "资产已被显式标记为退出，建议卖出"
                if amt > 1e-9
                else "资产已标记退出，但当前没有可卖持仓"
            )
        elif state == "ACTIVE_SUBSTITUTE":
            reason = (
                "主基金申购额度成为约束，作为其明确指定的替代基金买入以降低目标跟踪误差"
            )
        elif gap < 0:
            reason_code, reason = _overweight_hold_reason(
                reb, disp.get("exposure_owner", code)
            )
        elif gap > 0:
            if fe.gross_buy > 0:
                base = (
                    "受申购限额约束，先买入可执行额度"
                    if lim_app
                    else f"按 DCA 预算向低配资产投入 (Gap: {gap:.1f})"
                )
                reason = f"{base}；未完全执行：{u_label}" if u_label else base
            else:
                action, reason = "Hold", u_label or "当前没有可执行买入额度"
        else:
            action, reason = "Hold", "仓位已达标"

        row = {
            "code": code,
            "name": fund_names.get(code, code),
            "current_holding": fe.current_holding,
            "target_holding": fe.target_holding,
            "executable_holding": fe.executable_holding,
            "ideal_holding": fe.target_holding,
            "gap": gap,
            "action": action,
            "amount": amt,
            "monthly_buy_limit": disp["monthly_buy_limit"],
            "limit_applied": lim_app,
            "allocation_state": state,
            "execution_role": fe.execution_role,
            "buy_source": fe.buy_source,
            "buy_fee": disp["buy_fee"],
            "sell_fee": disp["sell_fee"],
            "net_sale_proceeds": disp["net_sale_proceeds"],
            "unspent_reason": u_reason,
            "unspent_reason_label": u_label,
            "reason": reason,
            "reason_code": reason_code,
        }
        if summary_rows is not None:
            row["executable_weight"] = summary_rows[code]["executable_weight"]
        advice.append(row)
    return advice


def _account_row(row, name, action, reason, amount, reason_code=None):
    return {
        **{k: row[k] for k in _ACCOUNT_ROW_KEYS},
        "name": name,
        "ideal_holding": row["target_holding"],
        "action": action,
        "amount": amount,
        "reason": reason,
        "reason_code": reason_code,
    }


def recommendation_response_fields(
    result: DecisionResult, summary: RecommendationSummary, fund_names: dict
) -> dict:
    exe = result.execution_plan
    alloc = dict(exe.allocation_diagnostics)
    alloc["unspent_reason_labels"] = {
        str(c): _unspent_label(str(r))
        for c, r in (alloc.get("unspent_reasons") or {}).items()
        if r
    }
    alloc["unspent_reason_label"] = _unspent_label(alloc.get("unspent_reason"))
    m, cash = summary.metrics, summary.cash
    rows = build_fund_advice(
        exe,
        summary.display_funds,
        fund_names,
        {},
        {},
        alloc,
        calculated_rows=summary.display_funds,
        summary_rows=summary.rows,
    )
    if m["display_risk_free"]:
        safe = summary.rows["RiskFree"]
        after, cur, rc = safe["executable_holding"], safe["current_holding"], None
        if after > cur + 1e-9:
            action, reason = "Buy", "剩余流动性转入货基"
        elif after + 1e-9 < cur:
            action, reason = "Sell", "赎回货基补足现金储备，到账前不计入可用现金"
        elif safe["gap"] < 0:
            action = "Hold"
            rc, reason = _overweight_hold_reason(m["rebalancing"], "RiskFree")
        else:
            action, reason = "Hold", "非风险仓位平衡"
        rows.append(
            _account_row(
                safe,
                "无风险资产 (货基)",
                action,
                reason,
                safe["gross_sell"] or safe["gross_buy"],
                rc,
            )
        )

    c_row = summary.rows["Cash"]
    c_after, c_cur = c_row["executable_holding"], c_row["current_holding"]
    c_act, c_reason = (
        ("存入", "保留现金；额度恢复、卖出款到账或下月新增资金时重新计算")
        if c_after > c_cur + 1e-9
        else ("取用", "调仓使用现金")
        if c_after + 1e-9 < c_cur
        else ("持有", "现金余额平衡")
    )
    rows.append(_account_row(c_row, "现金", c_act, c_reason, c_row["change_amount"]))
    if "PendingCash" in summary.rows:
        p = summary.rows["PendingCash"]
        rows.append(
            _account_row(
                p,
                "待到账卖出款",
                "Hold",
                "到账后更新现金余额并重新计算；不计入本次可用现金或现金底线",
                p["gap"],
            )
        )

    return {
        "projected_category_exposures": summary.deviations[
            "projected_category_exposures"
        ],
        "projected_total_wealth": cash["projected_total_wealth"],
        "projected_cash": cash["cash_after"],
        "rebalancing": alloc.get("rebalancing"),
        **{k: alloc[k] for k in S1_POLICY_FIELDS if k in alloc},
        **{
            k: m[k]
            for k in (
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
        "final_non_riskfree_fund_ratio": m["target_equity_ratio"],
        "cash_reserve_shortfall": cash["cash_reserve_shortfall"],
        **{
            k: summary.deviations[k]
            for k in (
                "target_reached",
                "target_deviations",
                "group_target_reached",
                "group_target_deviations",
            )
        },
        **{
            f"{p}_{k}": v
            for p in ("target", "current")
            for k, v in m[f"{p}_exposures"].items()
        },
        "current_risk_free_value": exe.current_risk_free,
        "current_cash": cash["opening_cash"],
        "target_risk_free_value": exe.target_risk_free,
        "target_cash_value": cash["target_cash"],
        "recommended_monthly_investment": cash["gross_buy"],
        "execution_allocation": alloc,
        "total_sell_net_proceeds": exe.total_net_sell_proceeds,
        "reused_sale_proceeds": exe.reused_sale_proceeds,
        "monthly_budget": cash["monthly_budget"],
        "pending_sale_proceeds": summary.settlement["pending_after"],
        "transaction_fees": summary.fees["transaction_fees"],
        "fund_advice": rows,
    }
