import { useEffect, useState } from 'react';
import {
    getStoredNumber,
    getStoredPercentWithLegacyRatioSupport
} from '../portfolioViewUtils';
import { getStoredBool, getStoredJson, localMonth } from './workbenchHelpers';

const cashKey = 'availableCash.v1';

function initialCash() {
    const saved = getStoredJson(cashKey, null);
    return saved?.month === localMonth() && Number.isFinite(saved.amount) && saved.amount > 0
        ? saved : { month: localMonth(), amount: 0 };
}

export function useWorkbenchSettings(fundCodes) {
    const [showAdvancedParams, setShowAdvancedParams] = useState(false);
    const [estimationWindow, setEstimationWindow] = useState(() => getStoredNumber('estimationWindow', 36));
    const [rebalanceBand, setRebalanceBand] = useState(() => getStoredNumber('rebalanceBand', 2));
    const [rebalanceEnabled, setRebalanceEnabled] = useState(() => localStorage.getItem('rebalanceEnabled') !== 'false');
    const [rebalanceTrimMode, setRebalanceTrimMode] = useState(() =>
        localStorage.getItem('rebalanceTrimMode') === 'to_target' ? 'to_target' : 'to_band');
    useEffect(() => {
        localStorage.setItem('rebalanceEnabled', String(rebalanceEnabled));
        localStorage.setItem('rebalanceTrimMode', rebalanceTrimMode);
    }, [rebalanceEnabled, rebalanceTrimMode]);

    const [carryConfirmed, setCarryConfirmed] = useState(false);
    const [cash, setCash] = useState(initialCash);
    const availableCash = cash.month === localMonth() ? cash.amount : 0;
    const setAvailableCash = value => {
        const month = localMonth();
        const amount = Number(value);
        setCash({ month, amount: value });
        if (Number.isFinite(amount) && amount > 0) {
            localStorage.setItem(cashKey, JSON.stringify({ month, amount }));
        } else {
            localStorage.removeItem(cashKey);
        }
    };
    useEffect(() => {
        if (!cash.amount) return;
        let timer;
        const expire = () => {
            clearTimeout(timer);
            const now = new Date();
            if (cash.month !== localMonth()) {
                setCash({ month: localMonth(), amount: 0 });
                setCarryConfirmed(false);
                return;
            }
            // Recheck long months before reaching the browser timeout limit.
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
    const [pendingSells, setPendingSells] = useState(() => getStoredJson('pendingSells', {}));
    const [redemptionLimits, setRedemptionLimits] = useState(() => getStoredJson('redemptionLimits', {}));
    const [addedExceptionCodes, setAddedExceptionCodes] = useState([]);
    const exceptionCodes = fundCodes.filter(code => addedExceptionCodes.includes(code)
        || (pendingSells[code] !== undefined && pendingSells[code] !== '')
        || (redemptionLimits[code] !== undefined && redemptionLimits[code] !== ''));
    const updateException = (code, value, state, setter, storageKey) => {
        const next = { ...state, [code]: value };
        setter(next);
        localStorage.setItem(storageKey, JSON.stringify(next));
    };
    const removeException = code => {
        setAddedExceptionCodes(previous => previous.filter(item => item !== code));
        updateException(code, '', pendingSells, setPendingSells, 'pendingSells');
        updateException(code, '', redemptionLimits, setRedemptionLimits, 'redemptionLimits');
    };

    const [minimumCashReserve, setMinimumCashReserve] = useState(() => getStoredNumber('minimumCashReserve', 0));
    const [enableCvarConstraint, setEnableCvarConstraint] = useState(() => getStoredBool('enableCvarConstraint', true));
    const [cvarConfidence, setCvarConfidence] = useState(() => getStoredPercentWithLegacyRatioSupport('cvarConfidence', 95));
    const [cvarLimit, setCvarLimit] = useState(() => getStoredPercentWithLegacyRatioSupport('cvarLimit', 8));
    const [riskHorizonDays, setRiskHorizonDays] = useState(() => getStoredNumber('riskHorizonDays', 21));
    const [enableDrawdownConstraint, setEnableDrawdownConstraint] = useState(() => getStoredBool('enableDrawdownConstraint', true));
    const [maxDrawdownLimit, setMaxDrawdownLimit] = useState(() => getStoredPercentWithLegacyRatioSupport('maxDrawdownLimit', 20));
    const [planningPeriodDays, setPlanningPeriodDays] = useState(() => getStoredNumber('planningPeriodDays', 30));
    const [plannedPurchaseDays, setPlannedPurchaseDays] = useState(() => getStoredNumber('estimatedTradingDays', 21));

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
