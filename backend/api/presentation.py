from math import inf

from core.recommendation_summary import RecommendationSummary, fund_display_values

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


def _unspent_reason_label(reason: str | None) -> str | None:
    if not reason:
        return None
    return _UNSPENT_REASON_LABELS.get(reason, reason)


def build_fund_advice(
    execution,
    unique_fund_codes,
    fund_names,
    fund_monthly_limits,
    allocation_unspent_reasons,
    allocation_diagnostics,
    *,
    calculated_rows=None,
):
    """Present the execution result without recalculating trades or targets."""
    fund_advice = []
    for code in unique_fund_codes:
        fund_execution = execution.funds[code]
        display = (
            calculated_rows[code]
            if calculated_rows is not None
            else fund_display_values(
                fund_execution,
                fund_monthly_limits.get(code, inf),
                allocation_unspent_reasons.get(code),
                allocation_diagnostics,
            )
        )
        gap_val = display["gap"]
        allocation_state = fund_execution.allocation_state
        action = fund_execution.action
        amount = display["amount"]
        reason = "持有"
        reason_code = None
        unspent_reason = display["unspent_reason"]
        limit_applied = display["limit_applied"]
        unspent_reason_label = _unspent_reason_label(unspent_reason)

        if allocation_state == "REBALANCE":
            reason = f"超配且组合历史波动高于目标，卖出降低波动。预计费用 {display['sell_fee']:.2f} 元。下期到账并授权后再安排"
        elif allocation_state == "RESERVE_REPAIR":
            reason = f"卖出部分持仓补足现金储备，按配置费率估算费用 {display['sell_fee']:.2f} 元；到账前不计入可用现金"
        elif allocation_state == "EXIT":
            if amount > 1e-9:
                reason = "资产已被显式标记为退出，建议卖出"
            else:
                reason = "资产已标记退出，但当前没有可卖持仓"
        elif allocation_state == "ACTIVE_SUBSTITUTE":
            reason = (
                "主基金申购额度成为约束，作为其明确指定的替代基金买入以降低目标跟踪误差"
            )
        elif gap_val < 0:
            reason_code, reason = _overweight_hold_reason(
                allocation_diagnostics.get("rebalancing") or {},
                display.get("exposure_owner", code),
            )
        elif gap_val > 0:
            if fund_execution.gross_buy > 0:
                if limit_applied:
                    reason = "受申购限额约束，先买入可执行额度"
                else:
                    reason = f"按 DCA 预算向低配资产投入 (Gap: {gap_val:.1f})"
            else:
                action = "Hold"
                reason = unspent_reason_label or "当前没有可执行买入额度"

            # Preserve the useful action text while making a partial buy's
            # remaining gap explicit instead of silently implying that it
            # was merely being observed.
            if fund_execution.gross_buy > 0 and unspent_reason_label:
                reason = f"{reason}；未完全执行：{unspent_reason_label}"
        else:
            action = "Hold"
            reason = "仓位已达标"

        # target_val is already calculated as the ideal target (current + gap)

        fund_advice.append(
            {
                "code": code,
                "name": fund_names.get(code, code),
                "current_holding": fund_execution.current_holding,
                "target_holding": fund_execution.target_holding,
                "executable_holding": fund_execution.executable_holding,
                "ideal_holding": fund_execution.target_holding,
                "gap": gap_val,
                "action": action,
                "amount": amount,
                "monthly_buy_limit": display["monthly_buy_limit"],
                "limit_applied": limit_applied,
                "allocation_state": allocation_state,
                "execution_role": fund_execution.execution_role,
                "buy_source": fund_execution.buy_source,
                "buy_fee": display["buy_fee"],
                "sell_fee": display["sell_fee"],
                "net_sale_proceeds": display["net_sale_proceeds"],
                "unspent_reason": unspent_reason,
                "unspent_reason_label": unspent_reason_label,
                "reason": reason,
                "reason_code": reason_code,
            }
        )

    return fund_advice


def finalize_fund_advice(fund_advice, summary: RecommendationSummary):
    """Give account rows their existing labels and use the shared projection."""
    rows = [
        {**row, "executable_weight": summary.rows[row["code"]]["executable_weight"]}
        for row in fund_advice
    ]
    if summary.metrics["display_risk_free"]:
        safe = summary.rows["RiskFree"]
        after, current = safe["executable_holding"], safe["current_holding"]
        reason_code = None
        if after > current + 1e-9:
            action, reason = "Buy", "剩余流动性转入货基"
        elif after + 1e-9 < current:
            action, reason = "Sell", "赎回货基补足现金储备，到账前不计入可用现金"
        elif safe["gap"] < 0:
            action = "Hold"
            reason_code, reason = _overweight_hold_reason(
                summary.metrics["rebalancing"], "RiskFree"
            )
        else:
            action = "Hold"
            reason = "非风险仓位平衡"
        rows.append(
            _account_row(
                safe,
                "无风险资产 (货基)",
                action,
                reason,
                safe["gross_sell"] or safe["gross_buy"],
                reason_code,
            )
        )

    cash = summary.rows["Cash"]
    after, current = cash["executable_holding"], cash["current_holding"]
    if after > current + 1e-9:
        action, reason = (
            "存入",
            "保留现金；额度恢复、卖出款到账或下月新增资金时重新计算",
        )
    elif after + 1e-9 < current:
        action, reason = "取用", "调仓使用现金"
    else:
        action, reason = "持有", "现金余额平衡"
    rows.append(_account_row(cash, "现金", action, reason, cash["change_amount"]))

    if "PendingCash" in summary.rows:
        pending = summary.rows["PendingCash"]
        rows.append(
            _account_row(
                pending,
                "待到账卖出款",
                "Hold",
                "到账后更新现金余额并重新计算；不计入本次可用现金或现金底线",
                pending["gap"],
            )
        )
    return rows


def _account_row(row, name, action, reason, amount, reason_code=None):
    return {
        **{
            key: row[key]
            for key in (
                "code",
                "current_holding",
                "target_holding",
                "executable_holding",
                "executable_weight",
                "gap",
            )
        },
        "name": name,
        "ideal_holding": row["target_holding"],
        "action": action,
        "amount": amount,
        "reason": reason,
        "reason_code": reason_code,
    }
