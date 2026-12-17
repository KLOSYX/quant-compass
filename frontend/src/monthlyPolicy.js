// Shared by the visible plan and the exported report. All values come from core.
export function policyNotes(plan, language) {
    if (!plan?.policy_version) return [];
    const zh = language === 'zh';
    const label = (cn, en) => zh ? cn : en;
    const amount = value => Number.isFinite(value)
        ? value.toLocaleString(zh ? 'zh-CN' : 'en-US', {style: 'currency', currency: 'CNY'}) : '—';
    const pct = value => Number.isFinite(value)
        ? value.toLocaleString(zh ? 'zh-CN' : 'en-US', {style: 'percent', minimumFractionDigits: 2}) : '—';
    const risk = plan.risk_sale_analysis || {};
    const note = plan.return_adjustment_advisory || {};
    const lines = [];
    lines.push(label('投资基数 / 本月可用 / 未授权结转', 'Investment base / available this month / unallocated carryover')
        + '  ' + [plan.investment_capital, plan.authorized_budget, plan.carry_cash].map(amount).join(' / '));
    if (plan.carry_warning || plan.carry_confirmed === false || risk.status === 'carry_unconfirmed') {
        lines.push(label('请核对并勾选本期结转。未确认时，结转按零计入投资基数，暂缓普通减仓。', 'Check carryover cash. Unconfirmed carryover counts as zero in the investment base. Ordinary sales are on hold.'));
    }
    if (risk.status === 'insufficient_history') {
        lines.push(label('可核实的共同历史不足 24 个月，暂缓风险减仓。', 'Under 24 verified common months. Risk sales are on hold.'));
    }
    if (Number.isFinite(risk.volatility_before)) {
        lines.push(label('历史年化波动估计 · 买入后 / 减仓后 / 目标', 'Historical annual volatility · after buying / after selling / target')
            + '  ' + [risk.volatility_before, risk.volatility_after, risk.target_volatility].map(pct).join(' / '));
    }
    const reasons = {
        risk: label('风险减仓', 'Risk reduction'),
        exit: label('主动退出', 'Explicit exit'),
        reserve_repair: label('补足现金储备', 'Reserve repair')
    };
    for (const sale of plan.sale_decisions || []) {
        lines.push([reasons[sale.reason], sale.code, amount(sale.gross_sell),
            label('净待收 ', 'Net pending ') + amount(sale.net_pending)].join(' · '));
    }
    if (plan.pending_sale_proceeds > 0) {
        lines.push(label('待收 · 投资 / 修复', 'Pending · investment / reserve repair') + '  ' + [plan.pending_investment_proceeds, plan.pending_reserve_proceeds].map(amount).join(' / '));
        lines.push(label('卖款本期不用。下期核实到账、更新现金并重新授权。', 'No sale proceeds are spendable this period. Reconcile and authorize next period.'));
    }
    if (plan.remaining_repair_shortfall > 0) {
        lines.push(label('预计到账后仍缺 ', 'Remaining after settlement ') + amount(plan.remaining_repair_shortfall));
    }
    if (Number.isFinite(note.historical_gap)) {
        lines.push(label('目标与当前的历史年化收益差 · 总计 / 配置 / 暂存现金 / 待收 / 费用', 'Historical annual return gap · total / allocation / cash / pending / fees')
            + '  ' + [note.historical_gap, note.configuration_gap, note.cash_gap, note.pending_gap, note.fee_gap].map(pct).join(' / '));
    }
    if (note.status === 'research_only') {
        lines.push(label('收益不足调整提示 · 不计入本月卖单', 'Return gap study · excluded from this month’s orders')
            + ' · ' + note.code + ' ' + amount(note.gross_sell));
        lines.push(label('模拟闲置一个月后买入 ', 'Simulated purchases after one idle month ')
            + Object.entries(note.simulated_buys).map(([code, value]) => code + ' ' + amount(value)).join(' · '));
        lines.push(label('12 个月费后历史差额 · 均值 / 95% 区间下界', '12-month historical gain after fees · mean / lower 95% bound')
            + '  ' + amount(note.mean_gain) + ' / ' + amount(note.lower_bound));
        lines.push(label('模拟费用', 'Simulated fees') + ' ' + amount(note.simulated_fees) + ' · ' + label('样本窗口数', 'Windows') + ' ' + note.windows);
        lines.push(label('下期复核到账和限额。样本少、区间重叠且经过筛选，不能据此预测收益。', 'Recheck settlement and limits next period. Small, overlapping, selected samples cannot predict future returns.'));
    } else if (note.status === 'insufficient_history' && risk.observations >= 24) {
        lines.push(label('收益调整研究需要至少 35 个完整月。', 'Return gap research requires 35 complete months.'));
    }
    return lines;
}
