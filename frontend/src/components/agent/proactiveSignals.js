import { formatCny } from '../../portfolioViewUtils';

const CASH_CODES = new Set(['Cash', 'PendingCash']);
const fmtMoney = value => formatCny(value, '¥0.00');

export function buildCioBriefRequest(t) {
    return {
        id: 'cio_brief',
        kind: 'cio_brief',
        scope: 'recommendation',
        reuseIfPresent: true,
        displayLabel: t('agent_cio_brief_btn'),
        prompt: t('agent_cio_brief_prompt')
    };
}

export function extractWorkbenchSignalCodes(state) {
    const { recommendationResult: rec, analysisResult: analysis, submittedPlan, isCurrentPlan, confirmedPoint, incompatibility } = state || {};
    const codes = [];
    const push = code => { if (!codes.includes(code)) codes.push(code); };

    if (isCurrentPlan && rec) {
        push('plan_ready');
        if (Number(rec.cash_reserve_shortfall) > 0.01) push('cash_reserve_shortfall');
        const exec = rec.execution_allocation;
        const unspent = Number(exec?.account_unspent_budget ?? exec?.unspent_budget) || 0;
        const anyLimit = (rec.fund_advice || []).some(r => !CASH_CODES.has(r.code) && r.limit_applied) || Boolean(exec?.fallback_used);
        const condCount = Object.values(rec.rebalancing?.conditional_buys_after_settlement || {}).filter(v => Number.isFinite(v) && v > 0).length;
        if (anyLimit) push('purchase_limit_applied');
        if (unspent > 0.01) push('unspent_cash_remaining');
        if ((Number(rec.pending_sale_proceeds) || 0) > 0.01 || condCount > 0) push('pending_settlement');
        if (rec.target_reached === false) push('target_not_reached');
        if (rec.optimizer_info?.cvar_preference_exceeded || rec.optimizer_info?.drawdown_preference_exceeded) push('risk_preference_exceeded');
    } else if (submittedPlan && !isCurrentPlan) {
        push('plan_stale');
    }

    if (incompatibility) push('target_incompatible');
    else if (analysis && !confirmedPoint) push('target_unconfirmed');
    if (analysis?.duplicate_exposure_warnings?.length > 0) push('duplicate_exposure_warning');

    const hw = analysis?.history_window;
    if (hw && (hw.needs_attention || hw.is_truncated || hw.short_sample_level === 'warning' || hw.short_sample_level === 'critical' || hw.limiting_funds?.length > 0)) {
        push('history_window_short');
    }
    return codes.slice(0, 12);
}

const SIMPLE_SIGNALS = [
    ['plan_stale', 'medium', 'stale', 'holdings_budget'],
    ['duplicate_exposure_warning', 'medium', 'duplicate', 'assets'],
    ['risk_preference_exceeded', 'medium', 'risk', 'recommendation'],
    ['target_unconfirmed', 'info', 'unconfirmed', 'frontier'],
    ['history_window_short', 'info', 'history', 'frontier']
];

const buildSignal = (code, severity, key, scope, t, overrides = {}) => {
    const ctaLabel = t(`agent_radar_${key}_cta`);
    return {
        id: code, code, severity, scope, kind: 'insight',
        title: t(`agent_radar_${key}_title`),
        detail: t(`agent_radar_${key}_detail`),
        ctaLabel, displayLabel: ctaLabel,
        prompt: t(`agent_radar_${key}_prompt`),
        ...overrides
    };
};

export function deriveProactiveSignals(state, t) {
    const codes = extractWorkbenchSignalCodes(state);
    const rec = state?.isCurrentPlan ? state?.recommendationResult : null;
    const unspent = Number(rec?.execution_allocation?.account_unspent_budget ?? rec?.execution_allocation?.unspent_budget) || 0;
    const shortfall = Number(rec?.cash_reserve_shortfall) || 0;
    const pendingTotal = Number(rec?.pending_sale_proceeds) || 0;
    const signals = [];

    if (codes.includes('cash_reserve_shortfall')) {
        signals.push(buildSignal('cash_reserve_shortfall', 'high', 'shortfall', 'recommendation', t, {
            title: t('agent_radar_shortfall_title').replace('{amount}', fmtMoney(shortfall))
        }));
    }
    if (codes.includes('unspent_cash_remaining') || codes.includes('purchase_limit_applied') || codes.includes('pending_settlement')) {
        const parts = [
            unspent > 0.01 && t('agent_radar_unspent_part').replace('{amount}', fmtMoney(unspent)),
            pendingTotal > 0.01 && t('agent_radar_pending_part').replace('{amount}', fmtMoney(pendingTotal))
        ].filter(Boolean);
        signals.push(buildSignal(
            codes.includes('purchase_limit_applied') ? 'purchase_limit_applied' : 'unspent_cash_remaining',
            'medium', 'friction', 'recommendation', t,
            { id: 'cash_friction', ...(parts.length ? { detail: parts.join(' · ') } : {}) }
        ));
    }
    if (codes.includes('plan_ready')) {
        signals.push({
            id: 'plan_ready', code: 'plan_ready', severity: 'info',
            title: t('agent_radar_brief_title'), detail: t('agent_radar_brief_detail'),
            ctaLabel: t('agent_cio_brief_btn'), ...buildCioBriefRequest(t)
        });
    }
    for (const [code, severity, key, scope] of SIMPLE_SIGNALS) {
        if (codes.includes(code)) signals.push(buildSignal(code, severity, key, scope, t));
    }
    return { signals, signalCodes: codes };
}

export function buildBriefFollowUps(state, t) {
    const specs = [
        ['followup_budget_up', 'budget'],
        ['followup_risk_deep', 'risk'],
        ...(state?.recommendationResult?.target_reached === false ? [['followup_rebalance', 'rebalance']] : [])
    ];
    return specs.map(([id, key]) => {
        const label = t(`agent_followup_${key}_label`);
        return { id, label, displayLabel: label, prompt: t(`agent_followup_${key}_prompt`), scope: 'recommendation', kind: 'insight' };
    });
}
