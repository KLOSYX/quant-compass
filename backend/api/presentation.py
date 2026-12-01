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
        unspent_reason = display["unspent_reason"]
        limit_applied = display["limit_applied"]
        unspent_reason_label = _unspent_reason_label(unspent_reason)

        if allocation_state == "REBALANCE":
            reason = f"新增资金后仍超配，卖出修复目标；预计费用 {display['sell_fee']:.2f} 元，净款到账后再核验买入"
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
            if allocation_state == "NO_NEW_BUY":
                reason = "目标权重为数值零，暂停新增买入但不自动卖出"
            else:
                reason = "偏差在容忍范围内或交易条件不足；新增资金优先投向低配资产"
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
        if after > current + 1e-9:
            action, reason = "Buy", "剩余流动性转入货基"
        elif after + 1e-9 < current:
            action, reason = "Sell", "赎回货基补充调仓资金"
        else:
            action, reason = "Hold", "非风险仓位平衡"
        rows.append(
            _account_row(
                safe,
                "无风险资产 (货基)",
                action,
                reason,
                safe["gross_sell"] or safe["gross_buy"],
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


def _account_row(row, name, action, reason, amount):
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
    }
