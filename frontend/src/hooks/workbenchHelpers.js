import { useCallback, useState } from 'react';
import {
    buildAssetCategoriesPayload,
    buildSubstituteForPayload,
    categorySlicesFromPoint
} from '../portfolioViewUtils';

export function localMonth() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

export const getStoredJson = (key, fallback) => {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch { return fallback; }
};

export const getStoredBool = (key, fallback) => {
    try {
        const raw = localStorage.getItem(key);
        return raw === null ? fallback : Boolean(JSON.parse(raw));
    } catch { return fallback; }
};

export function usePersistedState(key, initial, serialize = String) {
    const [value, setValue] = useState(initial);
    const update = useCallback(next => {
        setValue(prev => {
            const resolved = typeof next === 'function' ? next(prev) : next;
            if (!Object.is(resolved, prev)) localStorage.setItem(key, serialize(resolved));
            return resolved;
        });
    }, [key, serialize]);
    return [value, update];
}

export const usePersistedJson = (key, fallback) => (
    usePersistedState(key, () => getStoredJson(key, fallback), JSON.stringify)
);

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
    const sum = entries.reduce((acc, [, w]) => acc + w, 0);
    if (!entries.length || entries.some(([, w]) => !Number.isFinite(w) || w < 0) || Math.abs(sum - 1) > 1e-6) {
        return t('manual_invalid');
    }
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

export function formatErrorDetail(detail, status) {
    if (typeof detail === 'string' && detail) return detail;
    if (Array.isArray(detail) && detail.length > 0) {
        return detail.map(item => (typeof item === 'string' ? item : item?.msg || JSON.stringify(item))).join('; ');
    }
    return `Request failed (${status})`;
}

export async function postPortfolioRequest(endpoint, payload) {
    const response = await fetch(`/api/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(formatErrorDetail(body?.detail, response.status));
    }
    return response.json();
}

export function buildLimitsPayload(fundInvestmentLimits) {
    return Object.entries(fundInvestmentLimits || {}).reduce((acc, [code, limits]) => {
        const parsed = {};
        for (const field of ['daily_limit', 'monthly_limit']) {
            const num = parseFloat(limits?.[field]);
            if (!Number.isNaN(num) && num >= 0) parsed[field] = num;
        }
        if (Object.keys(parsed).length > 0) acc[code] = parsed;
        return acc;
    }, {});
}

export function buildExecutionPayload(s, live = false) {
    const allowedCodes = Array.isArray(s.fundCodes) ? new Set([...s.fundCodes, 'RiskFree']) : null;
    const nonEmpty = obj => Object.fromEntries(
        Object.entries(obj || {})
            .filter(([c, v]) => (!allowedCodes || allowedCodes.has(c)) && v !== null && v !== undefined && String(v).trim() !== '')
            .map(([c, v]) => [c, Number(v)])
            .filter(([, num]) => Number.isFinite(num))
    );
    return {
        rebalance_enabled: s.rebalanceEnabled,
        rebalance_trim_mode: s.rebalanceTrimMode,
        rebalance_band: parseOr(s.rebalanceBand, 0) / 100,
        available_existing_cash: s.cashMonth && s.cashMonth !== localMonth() ? 0 : parseOr(s.availableCash, 0),
        carry_cash: parseOr(s.carryCash, 0),
        carry_confirmed: Boolean(s.carryConfirmed),
        redemption_limits: nonEmpty(s.redemptionLimits),
        ...(live ? {
            ...(s.splitPending ? {
                pending_investment_proceeds: parseOr(s.pendingProceeds, 0),
                pending_reserve_proceeds: parseOr(s.pendingReserve, 0)
            } : { pending_sale_proceeds: parseOr(s.pendingProceeds, 0) }),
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
        estimation_window: parseOr(s.estimationWindow, 36, v => parseInt(v, 10)),
        minimum_cash_reserve: parseOr(s.minimumCashReserve, 0),
        enable_cvar_constraint: s.enableCvarConstraint,
        cvar_confidence: parseOr(s.cvarConfidence, 95) / 100,
        cvar_limit: parseOr(s.cvarLimit, 8) / 100,
        risk_horizon_days: parseOr(s.riskHorizonDays, 21, v => parseInt(v, 10)),
        enable_drawdown_constraint: s.enableDrawdownConstraint,
        max_drawdown_limit: parseOr(s.maxDrawdownLimit, 20) / 100,
        fund_investment_limits: buildLimitsPayload(s.fundInvestmentLimits)
    };
}

const FUND_MAP_KEYS = [
    'fundFees', 'fundBuyFees', 'fundSellFees', 'fundInvestmentLimits',
    'fundAssetCategories', 'fundHistoryProxies', 'pendingSells', 'redemptionLimits'
];

export function removeFundFromMaps(codeToRemove, state) {
    const next = {
        fundCodes: state.fundCodes.filter(code => code !== codeToRemove),
        addedExceptionCodes: (state.addedExceptionCodes || []).filter(code => code !== codeToRemove),
        fundSubstituteFor: Object.fromEntries(
            Object.entries(state.fundSubstituteFor).filter(([sub, pri]) => sub !== codeToRemove && pri !== codeToRemove)
        )
    };
    for (const key of FUND_MAP_KEYS) {
        const copy = { ...state[key] };
        delete copy[codeToRemove];
        next[key] = copy;
    }
    return next;
}

export const groupWeightsByCategory = (weights, fundAssetCategories, t) => (
    categorySlicesFromPoint({ weights }, fundAssetCategories, t)
);
