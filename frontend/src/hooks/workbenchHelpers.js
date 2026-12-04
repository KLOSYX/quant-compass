import {
    buildAssetCategoriesPayload,
    buildSubstituteForPayload
} from '../portfolioViewUtils';

export const getStoredJson = (key, fallback) => {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch { return fallback; }
};

export const parseOr = (value, fallback, parse = parseFloat) => {
    const parsed = parse(value);
    return Number.isNaN(parsed) ? fallback : parsed;
};

export const parseFees = values => Object.fromEntries(
    Object.entries(values).map(([code, value]) => [code, parseOr(value, 0) / 100])
);

export function targetProblem(point, fundCodes, substitutes, t) {
    const entries = Object.entries(point?.weights || {});
    if (!fundCodes.length) return t('target_universe_changed');
    if (!entries.length || entries.some(([, weight]) => !Number.isFinite(weight) || weight < 0)
        || Math.abs(entries.reduce((sum, [, weight]) => sum + weight, 0) - 1) > 1e-6) return t('manual_invalid');
    for (const [code, weight] of entries) {
        if (!fundCodes.includes(code)) {
            if (code !== 'RiskFree') return t('target_removed_fund').replace('{code}', code);
            if (weight <= 1e-12) return t('target_inactive_riskfree');
        }
        if (substitutes[code] && weight > 1e-12) {
            return t('target_positive_substitute').replace('{code}', code).replace('{primary}', substitutes[code]);
        }
    }
    return '';
}

export async function postPortfolioRequest(endpoint, payload) {
    const response = await fetch(`/api/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    if (!response.ok) throw new Error((await response.json()).detail);
    return response.json();
}

export function buildLimitsPayload(fundInvestmentLimits) {
    return Object.entries(fundInvestmentLimits || {}).reduce((acc, [code, limits]) => {
        const dailyLimit = parseFloat(limits?.daily_limit);
        const monthlyLimit = parseFloat(limits?.monthly_limit);
        const parsed = {};
        if (!Number.isNaN(dailyLimit) && dailyLimit >= 0) parsed.daily_limit = dailyLimit;
        if (!Number.isNaN(monthlyLimit) && monthlyLimit >= 0) parsed.monthly_limit = monthlyLimit;
        if (Object.keys(parsed).length > 0) acc[code] = parsed;
        return acc;
    }, {});
}

export function buildExecutionPayload(s, live = false) {
    const nonEmpty = obj => Object.fromEntries(
        Object.entries(obj || {}).filter(([, v]) => v !== '').map(([c, v]) => [c, Number(v)])
    );
    return {
        rebalance_enabled: s.rebalanceEnabled,
        rebalance_trim_mode: s.rebalanceTrimMode,
        rebalance_band: Number(s.rebalanceBand) / 100,
        available_existing_cash: Number(s.availableCash),
        redemption_limits: nonEmpty(s.redemptionLimits),
        ...(live ? {
            pending_sale_proceeds: Number(s.pendingProceeds),
            pending_sell_amounts: nonEmpty(s.pendingSells)
        } : {})
    };
}

export function buildAnalysisPayload(s, relationships) {
    return {
        fund_codes: s.fundCodes,
        fund_fees: parseFees(s.fundFees),
        asset_categories: buildAssetCategoriesPayload(s.fundCodes, s.fundAssetCategories),
        substitute_for: buildSubstituteForPayload(s.fundCodes, relationships),
        planning_period_days: Number(s.planningPeriodDays) || 30,
        planned_purchase_days: Number(s.plannedPurchaseDays) || 21,
        strategy_mode: 'fixed_weight',
        estimation_window: parseOr(s.estimationWindow, 36, value => parseInt(value, 10)),
        minimum_cash_reserve: parseOr(s.minimumCashReserve, 0),
        enable_cvar_constraint: s.enableCvarConstraint,
        cvar_confidence: parseOr(s.cvarConfidence, 95) / 100,
        cvar_limit: parseOr(s.cvarLimit, 8) / 100,
        risk_horizon_days: parseOr(s.riskHorizonDays, 21, value => parseInt(value, 10)),
        enable_drawdown_constraint: s.enableDrawdownConstraint,
        max_drawdown_limit: parseOr(s.maxDrawdownLimit, 20) / 100,
        fund_investment_limits: buildLimitsPayload(s.fundInvestmentLimits)
    };
}

export function removeFundFromMaps(codeToRemove, state) {
    const omit = obj => {
        const next = { ...obj };
        delete next[codeToRemove];
        return next;
    };
    return {
        fundCodes: state.fundCodes.filter(code => code !== codeToRemove),
        fundFees: omit(state.fundFees),
        fundInvestmentLimits: omit(state.fundInvestmentLimits),
        fundAssetCategories: omit(state.fundAssetCategories),
        fundHistoryProxies: omit(state.fundHistoryProxies),
        fundSubstituteFor: Object.fromEntries(
            Object.entries(state.fundSubstituteFor).filter(
                ([substitute, primary]) => substitute !== codeToRemove && primary !== codeToRemove
            )
        )
    };
}

export function groupWeightsByCategory(weights, fundAssetCategories, t) {
    const totals = {};
    Object.entries(weights || {}).forEach(([code, weight]) => {
        if (!Number.isFinite(weight) || weight <= 1e-6) return;
        const key = code === 'RiskFree' ? 'RiskFree' : (fundAssetCategories?.[code] || 'other');
        totals[key] = (totals[key] || 0) + weight;
    });
    return Object.entries(totals)
        .sort((a, b) => b[1] - a[1])
        .map(([key, weight]) => ({
            key,
            label: key === 'RiskFree' ? t('risk_free_asset') : t(`asset_category_${key}`),
            weight
        }));
}
