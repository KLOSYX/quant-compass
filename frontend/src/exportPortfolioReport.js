import { policyNotes } from './monthlyPolicy';
import { translations } from './i18n/translations';
import { localizedAdviceReason, strategyTranslations } from './i18n/strategyTranslations';
import { formatPercentValue, formatRatio } from './portfolioViewUtils';

const escapeHtml = value => String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

const format = (value, locale, options = {}) => new Intl.NumberFormat(locale, options).format(Number(value) || 0);
const money = (value, locale) => format(value, locale, { style: 'currency', currency: 'CNY' });
const percent = (value, locale) => value === null || value === undefined ? '—' : format(value, locale, { style: 'percent', minimumFractionDigits: 2 });

const CATEGORY_LABELS = {
    zh: {
        equity: '股票权益', bond: '债券', commodity: '商品', gold: '黄金',
        money_market: '货币基金', cash_equivalent: '现金等价物', other: '其他'
    },
    en: {
        equity: 'Equity', bond: 'Bond', commodity: 'Commodity', gold: 'Gold',
        money_market: 'Money Market', cash_equivalent: 'Cash Equivalent', other: 'Other'
    }
};

const renderTable = (headers, body) => (
    `<table><thead><tr>${headers.map(header => `<th>${escapeHtml(header)}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table>`
);

const knownProxyReasons = new Set(['overlap_quality_failed', 'overlap_quality_passed']);

function renderHistoryWindow(window, section, language) {
    if (!window) return '';
    const labels = strategyTranslations[language];
    const t = key => labels[`history_${key}`];
    const reasonLabel = reason => knownProxyReasons.has(reason) ? t(`reason_${reason}`) : reason;
    const fields = entries => entries.map(([key, value]) =>
        `<dt>${escapeHtml(t(key))}</dt><dd>${escapeHtml(value ?? '—')}</dd>`).join('');
    const tableRow = values => `<tr>${values.map(value => `<td>${escapeHtml(value ?? '—')}</td>`).join('')}</tr>`;
    const seen = new Set((window.limiting_funds || []).map(fund => fund.code));
    const limitingAll = [
        ...(window.limiting_funds || []),
        ...(window.replay_limiting_funds || []).filter(fund => !seen.has(fund.code))
    ];
    const rows = limitingAll.map(fund => tableRow([
        `${fund.name || ''} ${fund.code}`, fund.earliest_daily_date, fund.recovered_start_date_if_resolved, fund.recovered_months_if_resolved
    ])).join('');
    const records = (window.proxy_splices || []).map(row => {
        const applied = row.status === 'applied';
        const status = t(row.status);
        return `<h4>${escapeHtml(row.fund_code)} ← ${escapeHtml(row.proxy_name)} ${escapeHtml(row.proxy_code)} · ${escapeHtml(status)}</h4>`
            + '<dl>' + fields([
                ['source', t(row.selected_source || row.requested_source)],
                ...(applied ? [['proxy_start', row.proxy_start_date], ['real_start', row.fund_real_start_date]] : []),
                ['overlap', row.overlap_months], ['correlation', formatRatio(row.monthly_correlation, 3)],
                ['tracking', formatPercentValue(row.monthly_tracking_error)]
            ]) + '</dl>' + (applied ? '' : `<p>${t('no_splice')} ${escapeHtml(reasonLabel(row.reason))}</p>`);
    }).join('');
    const replayTruncated = Boolean(window.replay_truncated);
    const effectiveMonths = replayTruncated ? Math.min(window.common_months, window.replay_months) : window.common_months;
    return `<h2>${t(section)} · ${t('title')}</h2><dl>${fields([
        ['requested', window.requested_start_date], ['actual', window.actual_start_date], ['common', window.common_months],
        ...(replayTruncated ? [['replay_start', window.replay_start_date], ['replay_months', window.replay_months]] : [])
    ])}</dl>` + (replayTruncated ? `<p>${t('replay_truncated_note')}</p>` : '')
        + (effectiveMonths < 36 ? `<p>${t('cycle')}</p>` : '')
        + (rows ? renderTable(['limiting', 'real_start', 'recovered', 'recovered_months'].map(t), rows) : '')
        + (records ? `<h3>${t('provenance')}</h3>${records}` : '');
}

export const createPortfolioReportHtml = ({
    language = 'zh', generatedAt = new Date(), selectedPoint, fundNames = {},
    initialHoldings = {}, currentCash = 0, recommendationResult, analysisHistoryWindow, backtestHistoryWindow
}) => {
    if (!selectedPoint || !recommendationResult) throw Error('Missing calculated portfolio results');
    const isChinese = language !== 'en';
    const locale = isChinese ? 'zh-CN' : 'en-US';
    const labels = isChinese ? {
        title: '量化罗盘投资计划', time: '导出时间', allocation: '目前的投资资金分配', asset: '资产',
        value: '当前金额', cash: '闲置现金', target: '选定目标配置', weight: '目标权重',
        metrics: '历史算术年化收益 / 模型波动', plan: '最终定投计划', action: '操作', amount: '本次金额', after: '执行后持仓',
        ideal: '理论目标', afterWeight: '执行后权重', reason: '原因', budget: '每月预算', monthly: '建议本月投入', fundRatio: '建议目标基金组合仓位',
        equityExposure: '目标股票权益暴露', riskExposure: '目标风险资产暴露', categories: '资产类别暴露',
        category: '资产类别', currentCategory: '当前金额 / 占比', targetCategory: '目标金额 / 占比', projectedCategory: '执行后类别占比',
        curve: '收益统计口径', note: '目标权重由用户确认；历史均值和模型波动不保证未来表现，Cash 不计收益。'
    } : {
        title: 'Quant Compass Investment Plan', time: 'Exported', allocation: 'Current Capital Allocation', asset: 'Asset',
        value: 'Current Value', cash: 'Idle Cash', target: 'Selected Target Allocation', weight: 'Target Weight',
        metrics: 'Historical Arithmetic Return / Model Volatility', plan: 'Final DCA Plan', action: 'Action', amount: 'Amount', after: 'After Trade',
        ideal: 'Ideal Target', afterWeight: 'Post-trade Weight', reason: 'Reason', budget: 'Monthly Budget', monthly: 'Recommended This Month', fundRatio: 'Target Fund Allocation',
        equityExposure: 'Target Equity Exposure', riskExposure: 'Target Risk-Asset Exposure', categories: 'Asset Category Exposure',
        category: 'Asset Category', currentCategory: 'Current Value / Share', targetCategory: 'Target Value / Share', projectedCategory: 'Post-trade Category Share',
        curve: 'Return Methodology', note: 'Target weights require confirmation. Historical means and model volatility do not guarantee future performance. Cash earns no return.'
    };
    const holdings = Object.entries(initialHoldings).filter(([, value]) => Number(value) > 0);
    const currentRows = [...holdings, ['Cash', currentCash]].filter(([, value]) => Number(value) > 0).map(([code, value]) => (
        `<tr><td>${escapeHtml(code === 'Cash' ? labels.cash : fundNames[code] || code)}</td><td>${escapeHtml(money(value, locale))}</td></tr>`
    )).join('');
    const targetRows = Object.entries(selectedPoint.weights || {}).map(([code, weight]) => (
        `<tr><td>${escapeHtml(fundNames[code] || code)}</td><td>${escapeHtml(percent(weight, locale))}</td></tr>`
    )).join('');
    const advice = recommendationResult.fund_advice || [];
    const hasExecutableWeights = advice.some(row => Number.isFinite(row.executable_weight));
    const planHeaders = [labels.asset, labels.action, labels.amount, labels.after, labels.ideal];
    if (hasExecutableWeights) planHeaders.push(labels.afterWeight);
    planHeaders.push(labels.reason);
    const adviceRows = advice.map(row => {
        const cells = [row.name || row.code, row.action, money(row.amount, locale),
            money(row.executable_holding ?? row.target_holding, locale),
            money(row.ideal_holding ?? row.target_holding, locale)];
        if (hasExecutableWeights) {
            cells.push(percent(Number.isFinite(row.executable_weight) ? row.executable_weight : null, locale));
        }
        cells.push(localizedAdviceReason(row, language));
        return `<tr>${cells.map(value => `<td>${escapeHtml(value)}</td>`).join('')}</tr>`;
    }).join('');
    const currentValues = recommendationResult.current_category_values || {};
    const targetValues = recommendationResult.target_category_values || {};
    const currentExposures = recommendationResult.current_category_exposures || {};
    const targetExposures = recommendationResult.target_category_exposures || {};
    const projectedExposures = recommendationResult.projected_category_exposures;
    const categories = [...new Set([...Object.keys(currentValues), ...Object.keys(targetValues), ...Object.keys(projectedExposures || {})])];
    const categoryHeaders = [labels.category, labels.currentCategory, labels.targetCategory];
    if (projectedExposures) categoryHeaders.push(labels.projectedCategory);
    const categoryRows = categories.map(category => (
        `<tr><td>${escapeHtml(CATEGORY_LABELS[isChinese ? 'zh' : 'en'][category] || category)}</td>` +
        `<td>${escapeHtml(money(currentValues[category], locale))} / ${escapeHtml(percent(currentExposures[category], locale))}</td>` +
        `<td>${escapeHtml(money(targetValues[category], locale))} / ${escapeHtml(percent(targetExposures[category], locale))}</td>` +
        (projectedExposures ? `<td>${escapeHtml(percent(projectedExposures[category], locale))}</td>` : '') + '</tr>'
    )).join('');
    const monthly = Number(recommendationResult.recommended_monthly_investment) || 0;
    const fundRatio = recommendationResult.target_fund_ratio ?? recommendationResult.target_equity_ratio ?? 0;
    const categorySection = categories.length
        ? `<h2>${labels.categories}</h2>${renderTable(categoryHeaders, categoryRows)}`
        : '';
    const transactionFees = recommendationResult.transaction_fees;
    const feeLabel = translations[isChinese ? 'zh' : 'en'].total_transaction_fees;
    const feeSummary = `<span class="pill">${escapeHtml(feeLabel)}: <b>${escapeHtml(Number.isFinite(transactionFees) ? money(transactionFees, locale) : '—')}</b></span>`;
    const conditionalRows = Object.entries(recommendationResult.rebalancing?.conditional_buys_after_settlement || {}).map(([code, amount]) =>
        `<tr><td>${escapeHtml(fundNames[code] || code)}</td><td>${escapeHtml(money(amount, locale))}</td></tr>`
    ).join('');
    const conditionalSection = conditionalRows.length ? `<h2>${isChinese ? '到账后条件买入' : 'Conditional purchases after settlement'}</h2><p>${isChinese ? '卖出款实际到账后，更新账户并重新核验可购日期、资格和剩余额度；不计入本次可用现金。' : 'After proceeds settle, update the account and recheck dates, eligibility and remaining limits; these are not funded by current available cash.'}</p>${renderTable([labels.asset, labels.amount], conditionalRows)}` : '';
    const curve = `<p class="note">${isChinese ? '历史收益不是未来收益预测；未建立独立验证的长期预测模型，不生成十年复利预测。' : 'Historical returns are not forecasts. No ten-year projection is generated without an independently validated forecasting model.'}</p>`
        + renderHistoryWindow(analysisHistoryWindow, 'analysis', language)
        + renderHistoryWindow(backtestHistoryWindow, 'backtest', language);
    return `<!doctype html><html lang="${isChinese ? 'zh-CN' : 'en'}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${escapeHtml(labels.title)}</title><style>body{color:#172033;background:#f8fafc;font:15px/1.55 system-ui}main{max-width:1040px;margin:auto;padding:40px 24px}h2{margin-top:30px;border-bottom:2px solid #0ea5e9}.meta,.note{color:#64748b}.summary{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0}.pill{padding:10px;background:#e0f2fe;border-radius:8px}table{width:100%;border-collapse:collapse;background:white}th,td{padding:10px;border:1px solid #dbe4ee;text-align:left}th{background:#eaf5fb}svg{width:100%;background:white;border:1px solid #dbe4ee}@media print{main{padding:0}table,svg{break-inside:avoid}}</style></head><body><main><h1>${escapeHtml(labels.title)}</h1><p class="meta">${labels.time}: ${escapeHtml(generatedAt.toLocaleString(locale))}</p><h2>${labels.allocation}</h2>${renderTable([labels.asset, labels.value], currentRows)}<h2>${labels.target}</h2><p class="pill">${labels.metrics}: <b>${percent(selectedPoint.return, locale)} / ${percent(selectedPoint.risk, locale)}</b></p>${renderTable([labels.asset, labels.weight], targetRows)}${categorySection}<h2>${labels.plan}</h2><div class="summary"><span class="pill">${labels.budget}: <b>${money(recommendationResult.monthly_budget, locale)}</b></span><span class="pill">${labels.monthly}: <b>${money(monthly, locale)}</b></span>${feeSummary}<span class="pill">${labels.fundRatio}: <b>${percent(fundRatio, locale)}</b></span><span class="pill">${labels.equityExposure}: <b>${percent(recommendationResult.target_equity_exposure, locale)}</b></span><span class="pill">${labels.riskExposure}: <b>${percent(recommendationResult.target_risk_asset_exposure, locale)}</b></span></div>${renderTable(planHeaders, adviceRows)}${conditionalSection}${policyNotes(recommendationResult, language).map(line => `<p class="note">${escapeHtml(line)}</p>`).join('')}<h2>${labels.curve}</h2>${curve}<p class="note">${labels.note}</p></main></body></html>`;
};

export const downloadPortfolioReport = options => {
    const url = URL.createObjectURL(new Blob([createPortfolioReportHtml(options)], { type: 'text/html;charset=utf-8' }));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `quant-compass-investment-plan-${new Date().toISOString().slice(0, 10)}.html`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
};
