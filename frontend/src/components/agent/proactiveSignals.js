const CASH_CODES = new Set(['Cash', 'PendingCash']);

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
    const {
        recommendationResult: rec,
        analysisResult: analysis,
        submittedPlan,
        isCurrentPlan,
        confirmedPoint,
        incompatibility
    } = state || {};
    const codes = [];
    const push = code => { if (!codes.includes(code)) codes.push(code); };
    const hasCurrentPlan = Boolean(isCurrentPlan && rec);

    if (hasCurrentPlan) {
        push('plan_ready');
        if (Number(rec.cash_reserve_shortfall) > 0.01) push('cash_reserve_shortfall');
        const adviceRows = rec.fund_advice || [];
        const execution = rec.execution_allocation;
        const unspent = Number(execution?.account_unspent_budget ?? execution?.unspent_budget) || 0;
        const anyLimit = adviceRows.some(row => !CASH_CODES.has(row.code) && row.limit_applied) || Boolean(execution?.fallback_used);
        const pendingTotal = Number(rec.pending_sale_proceeds) || 0;
        const conditionalCount = Object.values(rec.rebalancing?.conditional_buys_after_settlement || {})
            .filter(val => Number.isFinite(val) && val > 0).length;
        if (anyLimit) push('purchase_limit_applied');
        if (unspent > 0.01) push('unspent_cash_remaining');
        if (pendingTotal > 0.01 || conditionalCount > 0) push('pending_settlement');
        if (rec.target_reached === false) push('target_not_reached');
        if (rec.optimizer_info?.cvar_preference_exceeded || rec.optimizer_info?.drawdown_preference_exceeded) {
            push('risk_preference_exceeded');
        }
    } else if (submittedPlan && !isCurrentPlan) {
        push('plan_stale');
    }

    if (incompatibility) push('target_incompatible');
    else if (analysis && !confirmedPoint) push('target_unconfirmed');

    if (Array.isArray(analysis?.duplicate_exposure_warnings) && analysis.duplicate_exposure_warnings.length > 0) {
        push('duplicate_exposure_warning');
    }
    const hw = analysis?.history_window;
    if (
        hw && (
            hw.needs_attention
            || hw.is_truncated
            || hw.short_sample_level === 'warning'
            || hw.short_sample_level === 'critical'
            || (Array.isArray(hw.limiting_funds) && hw.limiting_funds.length > 0)
        )
    ) {
        push('history_window_short');
    }
    return codes.slice(0, 12);
}

const fmtMoney = value => Number.isFinite(value) ? `¥${value.toFixed(2)}` : '¥0.00';

export function deriveProactiveSignals(state, t) {
    const codes = extractWorkbenchSignalCodes(state);
    const rec = state?.isCurrentPlan ? state?.recommendationResult : null;
    const execution = rec?.execution_allocation;
    const unspent = Number(execution?.account_unspent_budget ?? execution?.unspent_budget) || 0;
    const shortfall = Number(rec?.cash_reserve_shortfall) || 0;
    const pendingTotal = Number(rec?.pending_sale_proceeds) || 0;
    const signals = [];

    if (codes.includes('cash_reserve_shortfall')) {
        signals.push({
            id: 'cash_reserve_shortfall',
            code: 'cash_reserve_shortfall',
            severity: 'high',
            title: t('agent_radar_shortfall_title').replace('{amount}', fmtMoney(shortfall)),
            detail: t('agent_radar_shortfall_detail'),
            ctaLabel: t('agent_radar_shortfall_cta'),
            prompt: t('agent_radar_shortfall_prompt'),
            displayLabel: t('agent_radar_shortfall_cta'),
            scope: 'recommendation',
            kind: 'insight'
        });
    }

    if (codes.includes('unspent_cash_remaining') || codes.includes('purchase_limit_applied') || codes.includes('pending_settlement')) {
        const parts = [];
        if (unspent > 0.01) parts.push(t('agent_radar_unspent_part').replace('{amount}', fmtMoney(unspent)));
        if (pendingTotal > 0.01) parts.push(t('agent_radar_pending_part').replace('{amount}', fmtMoney(pendingTotal)));
        signals.push({
            id: 'cash_friction',
            code: codes.includes('purchase_limit_applied') ? 'purchase_limit_applied' : 'unspent_cash_remaining',
            severity: 'medium',
            title: t('agent_radar_friction_title'),
            detail: parts.length ? parts.join(' · ') : t('agent_radar_friction_detail'),
            ctaLabel: t('agent_radar_friction_cta'),
            prompt: t('agent_radar_friction_prompt'),
            displayLabel: t('agent_radar_friction_cta'),
            scope: 'recommendation',
            kind: 'insight'
        });
    }

    if (codes.includes('plan_ready')) {
        signals.push({
            id: 'plan_ready',
            code: 'plan_ready',
            severity: 'info',
            title: t('agent_radar_brief_title'),
            detail: t('agent_radar_brief_detail'),
            ctaLabel: t('agent_cio_brief_btn'),
            ...buildCioBriefRequest(t)
        });
    }

    if (codes.includes('plan_stale')) {
        signals.push({
            id: 'plan_stale',
            code: 'plan_stale',
            severity: 'medium',
            title: t('agent_radar_stale_title'),
            detail: t('agent_radar_stale_detail'),
            ctaLabel: t('agent_radar_stale_cta'),
            prompt: t('agent_radar_stale_prompt'),
            displayLabel: t('agent_radar_stale_cta'),
            scope: 'holdings_budget',
            kind: 'insight'
        });
    }

    if (codes.includes('duplicate_exposure_warning')) {
        signals.push({
            id: 'duplicate_exposure_warning',
            code: 'duplicate_exposure_warning',
            severity: 'medium',
            title: t('agent_radar_duplicate_title'),
            detail: t('agent_radar_duplicate_detail'),
            ctaLabel: t('agent_radar_duplicate_cta'),
            prompt: t('agent_radar_duplicate_prompt'),
            displayLabel: t('agent_radar_duplicate_cta'),
            scope: 'assets',
            kind: 'insight'
        });
    }

    if (codes.includes('risk_preference_exceeded')) {
        signals.push({
            id: 'risk_preference_exceeded',
            code: 'risk_preference_exceeded',
            severity: 'medium',
            title: t('agent_radar_risk_title'),
            detail: t('agent_radar_risk_detail'),
            ctaLabel: t('agent_radar_risk_cta'),
            prompt: t('agent_radar_risk_prompt'),
            displayLabel: t('agent_radar_risk_cta'),
            scope: 'recommendation',
            kind: 'insight'
        });
    }

    if (codes.includes('target_unconfirmed')) {
        signals.push({
            id: 'target_unconfirmed',
            code: 'target_unconfirmed',
            severity: 'info',
            title: t('agent_radar_unconfirmed_title'),
            detail: t('agent_radar_unconfirmed_detail'),
            ctaLabel: t('agent_radar_unconfirmed_cta'),
            prompt: t('agent_radar_unconfirmed_prompt'),
            displayLabel: t('agent_radar_unconfirmed_cta'),
            scope: 'frontier',
            kind: 'insight'
        });
    }

    if (codes.includes('history_window_short')) {
        signals.push({
            id: 'history_window_short',
            code: 'history_window_short',
            severity: 'info',
            title: t('agent_radar_history_title'),
            detail: t('agent_radar_history_detail'),
            ctaLabel: t('agent_radar_history_cta'),
            prompt: t('agent_radar_history_prompt'),
            displayLabel: t('agent_radar_history_cta'),
            scope: 'frontier',
            kind: 'insight'
        });
    }

    return { signals, signalCodes: codes };
}

export function buildBriefFollowUps(state, t) {
    const items = [
        {
            id: 'followup_budget_up',
            label: t('agent_followup_budget_label'),
            prompt: t('agent_followup_budget_prompt'),
            displayLabel: t('agent_followup_budget_label'),
            scope: 'recommendation',
            kind: 'insight'
        },
        {
            id: 'followup_risk_deep',
            label: t('agent_followup_risk_label'),
            prompt: t('agent_followup_risk_prompt'),
            displayLabel: t('agent_followup_risk_label'),
            scope: 'recommendation',
            kind: 'insight'
        }
    ];
    if (state?.recommendationResult?.target_reached === false) {
        items.push({
            id: 'followup_rebalance',
            label: t('agent_followup_rebalance_label'),
            prompt: t('agent_followup_rebalance_prompt'),
            displayLabel: t('agent_followup_rebalance_label'),
            scope: 'recommendation',
            kind: 'insight'
        });
    }
    return items;
}
