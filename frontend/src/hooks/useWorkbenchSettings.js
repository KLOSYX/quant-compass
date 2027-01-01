import { useEffect, useState } from 'react';
import { getStoredNumber, getStoredPercentWithLegacyRatioSupport } from '../portfolioViewUtils';
import { getStoredBool, getStoredJson, localMonth, usePersistedJson, usePersistedState } from './workbenchHelpers';

const CASH_KEY = 'availableCash.v1';

function initialCash() {
    const saved = getStoredJson(CASH_KEY, null);
    return saved?.month === localMonth() && Number.isFinite(saved.amount) && saved.amount > 0
        ? saved : { month: localMonth(), amount: 0 };
}

export function useWorkbenchSettings(fundCodes) {
    const [showAdvancedParams, setShowAdvancedParams] = useState(false);
    const [estimationWindow, setEstimationWindow] = usePersistedState('estimationWindow', () => getStoredNumber('estimationWindow', 36));
    const [rebalanceBand, setRebalanceBand] = usePersistedState('rebalanceBand', () => getStoredNumber('rebalanceBand', 2));
    const [rebalanceEnabled, setRebalanceEnabled] = usePersistedState('rebalanceEnabled', () => localStorage.getItem('rebalanceEnabled') !== 'false');
    const [rebalanceTrimMode, setRebalanceTrimMode] = usePersistedState('rebalanceTrimMode', () =>
        localStorage.getItem('rebalanceTrimMode') === 'to_target' ? 'to_target' : 'to_band');
    const [carryConfirmed, setCarryConfirmed] = useState(false);
    const [cash, setCash] = useState(initialCash);
    const availableCash = cash.month === localMonth() ? cash.amount : 0;

    const setAvailableCash = value => {
        const month = localMonth();
        const amount = Number(value);
        setCash({ month, amount: value });
        if (Number.isFinite(amount) && amount > 0) localStorage.setItem(CASH_KEY, JSON.stringify({ month, amount }));
        else localStorage.removeItem(CASH_KEY);
    };

    useEffect(() => {
        if (!cash.amount) return undefined;
        let timer;
        const expire = () => {
            clearTimeout(timer);
            const now = new Date();
            if (cash.month !== localMonth()) {
                setCash({ month: localMonth(), amount: 0 });
                setCarryConfirmed(false);
                return;
            }
            const next = new Date(now.getFullYear(), now.getMonth() + 1, 1);
            timer = setTimeout(expire, Math.min(next - now, 2_147_483_647));
        };
        expire();
        window.addEventListener('focus', expire);
        return () => {
            clearTimeout(timer);
            window.removeEventListener('focus', expire);
        };
    }, [cash]);

    const [carryCash, setCarryCash] = useState(0);
    const [pendingReserve, setPendingReserve] = useState(() => getStoredNumber('pendingProceeds', 0));
    const [authorizeNext, setAuthorizeNext] = useState(false);
    const [pendingProceeds, setPendingProceeds] = useState(0);
    const [pendingSells, setPendingSells] = usePersistedJson('pendingSells', {});
    const [redemptionLimits, setRedemptionLimits] = usePersistedJson('redemptionLimits', {});
    const [addedExceptionCodes, setAddedExceptionCodes] = useState([]);
    const exceptionCodes = fundCodes.filter(code => addedExceptionCodes.includes(code)
        || (pendingSells[code] !== undefined && pendingSells[code] !== '')
        || (redemptionLimits[code] !== undefined && redemptionLimits[code] !== ''));

    const updateException = (code, value, state, setter) => setter({ ...state, [code]: value });
    const removeException = code => {
        setAddedExceptionCodes(prev => prev.filter(item => item !== code));
        setPendingSells(prev => ({ ...prev, [code]: '' }));
        setRedemptionLimits(prev => ({ ...prev, [code]: '' }));
    };

    const [minimumCashReserve, setMinimumCashReserve] = usePersistedState('minimumCashReserve', () => getStoredNumber('minimumCashReserve', 0));
    const [enableCvarConstraint, setEnableCvarConstraint] = usePersistedState('enableCvarConstraint', () => getStoredBool('enableCvarConstraint', true), JSON.stringify);
    const [cvarConfidence, setCvarConfidence] = usePersistedState('cvarConfidence', () => getStoredPercentWithLegacyRatioSupport('cvarConfidence', 95));
    const [cvarLimit, setCvarLimit] = usePersistedState('cvarLimit', () => getStoredPercentWithLegacyRatioSupport('cvarLimit', 8));
    const [riskHorizonDays, setRiskHorizonDays] = usePersistedState('riskHorizonDays', () => getStoredNumber('riskHorizonDays', 21));
    const [enableDrawdownConstraint, setEnableDrawdownConstraint] = usePersistedState('enableDrawdownConstraint', () => getStoredBool('enableDrawdownConstraint', true), JSON.stringify);
    const [maxDrawdownLimit, setMaxDrawdownLimit] = usePersistedState('maxDrawdownLimit', () => getStoredPercentWithLegacyRatioSupport('maxDrawdownLimit', 20));
    const [planningPeriodDays, setPlanningPeriodDays] = usePersistedState('planningPeriodDays', () => getStoredNumber('planningPeriodDays', 30));
    const [plannedPurchaseDays, setPlannedPurchaseDays] = usePersistedState('estimatedTradingDays', () => getStoredNumber('estimatedTradingDays', 21));

    return {
        rebalanceEnabled, setRebalanceEnabled, rebalanceTrimMode, setRebalanceTrimMode,
        showAdvancedParams, setShowAdvancedParams, minimumCashReserve, setMinimumCashReserve,
        carryCash, setCarryCash, carryConfirmed, setCarryConfirmed,
        pendingReserve, setPendingReserve, splitPending: true, authorizeNext, setAuthorizeNext,
        cashMonth: cash.month, availableCash, setAvailableCash, pendingProceeds, setPendingProceeds,
        exceptionCodes, pendingSells, setPendingSells, redemptionLimits, setRedemptionLimits,
        updateException, removeException, addedExceptionCodes, setAddedExceptionCodes,
        plannedPurchaseDays, setPlannedPurchaseDays, planningPeriodDays, setPlanningPeriodDays,
        rebalanceBand, setRebalanceBand, estimationWindow, setEstimationWindow,
        enableCvarConstraint, setEnableCvarConstraint, cvarConfidence, setCvarConfidence,
        cvarLimit, setCvarLimit, riskHorizonDays, setRiskHorizonDays,
        enableDrawdownConstraint, setEnableDrawdownConstraint, maxDrawdownLimit, setMaxDrawdownLimit
    };
}
