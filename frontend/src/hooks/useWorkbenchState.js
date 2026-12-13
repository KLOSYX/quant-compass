import { useState, useEffect, useRef, useCallback } from 'react';
import { bindRecommendation } from '../components/agent/AgentContextBuilder';
import { downloadPortfolioReport } from '../exportPortfolioReport';
import { sameTargetWeights } from '../TargetChangePreview';
import {
    getISODate,
    getStoredNumber,
    getStoredPercentWithLegacyRatioSupport,
    sanitizeLegacyHoldings,
    getRecommendedFrontierPoint
} from '../portfolioViewUtils';

import {
    getStoredJson,
    getStoredBool,
    parseFees,
    targetProblem,
    postPortfolioRequest,
    buildExecutionPayload,
    buildAnalysisPayload,
    removeFundFromMaps
} from './workbenchHelpers';
import { getActionableProxyFunds } from '../components/HistoryProxyBatchCard';
import { commitHoldingsImport } from './holdingsImportApply';

export { targetProblem };

export function useWorkbenchState({ t, language, onProgressChange, externalView, onViewChange }) {
    const [internalView, setInternalView] = useState('home');
    const activeView = externalView ?? internalView;
    const setActiveView = next => {
        setInternalView(next);
        onViewChange?.(next);
    };
    const [monthlyStep, setMonthlyStep] = useState(1);
    const [goalStep, setGoalStep] = useState(1);

    const [fundCodes, setFundCodes] = useState(() => getStoredJson('fundCodes', []));
    const [fundFees, setFundFees] = useState(() => getStoredJson('fundFees', {}));
    const [fundBuyFees, setFundBuyFees] = useState(() => getStoredJson('fundBuyFees', {}));
    const [fundSellFees, setFundSellFees] = useState(() => getStoredJson('fundSellFees', {}));
    const [fundInvestmentLimits, setFundInvestmentLimits] = useState(() => getStoredJson('fundInvestmentLimits', {}));
    const [fundSubstituteFor, setFundSubstituteFor] = useState(() => getStoredJson('fundSubstituteFor', {}));
    const [fundHistoryProxies, setFundHistoryProxies] = useState(() => getStoredJson('fundHistoryProxies', {}));
    const [fundNames, setFundNames] = useState(() => getStoredJson('fundNames', {}));
    const [fundAssetCategories, setFundAssetCategories] = useState(() => getStoredJson('fundAssetCategories', {}));
    const [startDate, setStartDate] = useState(() => {
        const saved = localStorage.getItem('startDate');
        if (saved) return saved;
        const d = new Date();
        d.setFullYear(d.getFullYear() - 3);
        return getISODate(d);
    });
    const [endDate, setEndDate] = useState(() => localStorage.getItem('endDate') || getISODate(new Date()));

    const [analysisResult, setAnalysisResult] = useState(null);
    const [confirmedPoint, setConfirmedPoint] = useState(() => {
        const saved = getStoredJson('confirmedTarget', null);
        return saved ? { ...saved, risk: null, return: null } : null;
    });
    const selectedPoint = confirmedPoint ?? analysisResult?.fallback_target;
    const problemWith = point => targetProblem(point, fundCodes, fundSubstituteFor, t);
    const incompatibility = problemWith(selectedPoint);
    const hasTarget = !incompatibility;
    const hasConfirmedTarget = Boolean(confirmedPoint && hasTarget);
    const [restoredCodes] = useState(() => new Set(hasConfirmedTarget ? fundCodes : []));
    const [targetPreview, setTargetPreview] = useState(null);
    const [previousTarget, setPreviousTarget] = useState(() => getStoredJson('previousConfirmedTarget', null));
    const [targetNotice, setTargetNotice] = useState('');

    const [monthlyInvestment, setMonthlyInvestment] = useState(() => localStorage.getItem('monthlyInvestment') || '');
    const [initialHoldings, setInitialHoldings] = useState(() => sanitizeLegacyHoldings(getStoredJson('initialHoldings', {})));
    const [currentCash, setCurrentCash] = useState(() => localStorage.getItem('currentCash') || '');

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

    const [availableCash, setAvailableCash] = useState(() => getStoredNumber('availableCash', 0));
    const [pendingProceeds, setPendingProceeds] = useState(() => getStoredNumber('pendingProceeds', 0));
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

    const [strategyResult, setStrategyResult] = useState(null);
    const [recommendationResult, setRecommendationResult] = useState(null);
    const [pendingHistoryCheck, setPendingHistoryCheck] = useState(null);
    const [submittedPlan, setSubmittedPlan] = useState(null);
    const [checkedActions, setCheckedActions] = useState({});
    const activeSubmission = useRef(null);
    const analysisRevision = useRef(0);
    const backtestRevision = useRef(0);
    const [agentBinding, setAgentBinding] = useState(null);
    const [error, setError] = useState(null);
    const [loading, setLoading] = useState({ analysis: false, strategy: false, recommendation: false });
    const [budgetError, setBudgetError] = useState('');

    const activeHistoryProxiesPayload = (proxies = fundHistoryProxies, relationships = fundSubstituteFor) =>
        Object.fromEntries(Object.entries(proxies).filter(([code]) => fundCodes.includes(code) && !relationships[code]));

    const saveHistoryProxies = next => {
        setFundHistoryProxies(next);
        localStorage.setItem('fundHistoryProxies', JSON.stringify(next));
    };

    const clearAnalysisOutputs = () => {
        analysisRevision.current++;
        backtestRevision.current++;
        setLoading(prev => ({ ...prev, analysis: false, strategy: false }));
        setAnalysisResult(null);
        setPendingHistoryCheck(null);
        setTargetPreview(null);
        setTargetNotice('');
        setStrategyResult(null);
        setRecommendationResult(null);
        setCheckedActions({});
        activeSubmission.current = null;
        setSubmittedPlan(null);
    };

    const rememberFundNames = useCallback(names => {
        if (!names) return;
        setFundNames(previous => {
            const changed = Object.entries(names).filter(([code, name]) =>
                name && name !== previous[code] && (name !== code || !previous[code]));
            if (!changed.length) return previous;
            const merged = { ...previous, ...Object.fromEntries(changed) };
            localStorage.setItem('fundNames', JSON.stringify(merged));
            return merged;
        });
    }, []);

    useEffect(() => {
        const missingCodes = fundCodes.filter(code => !fundNames[code] && !restoredCodes.has(code));
        if (missingCodes.length === 0) return undefined;
        let cancelled = false;
        fetch('/api/fund_names', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ fund_codes: missingCodes })
        })
            .then(async response => {
                if (!response.ok) throw new Error((await response.json()).detail);
                return response.json();
            })
            .then(result => {
                if (!cancelled) rememberFundNames(result.fund_names);
            })
            .catch(() => {});
        return () => { cancelled = true; };
    }, [fundCodes, fundNames, restoredCodes, rememberFundNames]);

    const handleFeeChange = (code, fee) => {
        const next = { ...fundFees, [code]: fee };
        setFundFees(next);
        localStorage.setItem('fundFees', JSON.stringify(next));
    };

    const handleBuyFeeChange = (code, fee) => {
        const next = { ...fundBuyFees, [code]: fee };
        setFundBuyFees(next);
        localStorage.setItem('fundBuyFees', JSON.stringify(next));
    };

    const handleSellFeeChange = (code, fee) => {
        const next = { ...fundSellFees, [code]: fee };
        setFundSellFees(next);
        localStorage.setItem('fundSellFees', JSON.stringify(next));
    };

    const handleInvestmentLimitChange = (code, field, value) => {
        const next = {
            ...fundInvestmentLimits,
            [code]: { ...(fundInvestmentLimits[code] || {}), [field]: value }
        };
        setFundInvestmentLimits(next);
        localStorage.setItem('fundInvestmentLimits', JSON.stringify(next));
    };

    const handleAddFundCode = code => {
        if (!code || fundCodes.includes(code)) return false;
        const next = [...fundCodes, code];
        clearAnalysisOutputs();
        setFundCodes(next);
        localStorage.setItem('fundCodes', JSON.stringify(next));
        handleFeeChange(code, '');
        const limits = { ...fundInvestmentLimits, [code]: { daily_limit: '', monthly_limit: '' } };
        setFundInvestmentLimits(limits);
        localStorage.setItem('fundInvestmentLimits', JSON.stringify(limits));
        const categories = { ...fundAssetCategories, [code]: 'other' };
        setFundAssetCategories(categories);
        localStorage.setItem('fundAssetCategories', JSON.stringify(categories));
        return true;
    };

    const handleRemoveAsset = codeToRemove => {
        clearAnalysisOutputs();
        const next = removeFundFromMaps(codeToRemove, {
            fundCodes, fundFees, fundBuyFees, fundSellFees, fundInvestmentLimits,
            fundAssetCategories, fundHistoryProxies, fundSubstituteFor,
            pendingSells, redemptionLimits, addedExceptionCodes
        });
        saveHistoryProxies(next.fundHistoryProxies);
        setFundCodes(next.fundCodes); setFundFees(next.fundFees);
        setFundBuyFees(next.fundBuyFees); setFundSellFees(next.fundSellFees);
        setFundInvestmentLimits(next.fundInvestmentLimits);
        setFundAssetCategories(next.fundAssetCategories);
        setFundSubstituteFor(next.fundSubstituteFor);
        setPendingSells(next.pendingSells); setRedemptionLimits(next.redemptionLimits);
        setAddedExceptionCodes(next.addedExceptionCodes);
        ['fundCodes', 'fundFees', 'fundBuyFees', 'fundSellFees', 'fundInvestmentLimits',
            'fundAssetCategories', 'fundSubstituteFor', 'pendingSells', 'redemptionLimits']
            .forEach(key => localStorage.setItem(key, JSON.stringify(next[key])));
    };

    const handleAssetCategoryChange = (code, category) => {
        const next = { ...fundAssetCategories, [code]: category };
        clearAnalysisOutputs();
        setFundAssetCategories(next);
        localStorage.setItem('fundAssetCategories', JSON.stringify(next));
    };

    const handleHoldingChange = (code, value) => {
        const next = { ...initialHoldings, [code]: value };
        setInitialHoldings(next);
        localStorage.setItem('initialHoldings', JSON.stringify(next));
    };

    const handleClearStoredHolding = code => {
        const next = { ...initialHoldings };
        delete next[code];
        setInitialHoldings(next);
        localStorage.setItem('initialHoldings', JSON.stringify(next));
        setStrategyResult(null);
        setRecommendationResult(null);
    };

    const handleApplyHoldingsImport = importPlan => commitHoldingsImport(
        { fundCodes, fundNames, fundAssetCategories, fundFees, fundInvestmentLimits, initialHoldings, currentCash },
        { setInitialHoldings, setCurrentCash, setFundCodes, setFundNames, setFundAssetCategories, setFundFees, setFundInvestmentLimits, setAnalysisResult, setStrategyResult, setRecommendationResult },
        importPlan
    );

    const updateBacktestDate = (field, value) => {
        clearAnalysisOutputs();
        if (field === 'startDate') setStartDate(value);
        else setEndDate(value);
        localStorage.setItem(field, value);
    };

    const executionSettings = (live = false) => buildExecutionPayload({
        fundCodes, rebalanceEnabled, rebalanceTrimMode, rebalanceBand, availableCash,
        redemptionLimits, pendingProceeds, pendingSells
    }, live);

    const analysisSettings = (relationships = fundSubstituteFor) => buildAnalysisPayload({
        fundCodes, fundFees, fundAssetCategories, planningPeriodDays, plannedPurchaseDays,
        estimationWindow, minimumCashReserve, enableCvarConstraint, cvarConfidence, cvarLimit,
        riskHorizonDays, enableDrawdownConstraint, maxDrawdownLimit, fundInvestmentLimits
    }, relationships);

    const transactionFeeInputs = () => ({ buy_fee: parseFees(fundBuyFees), sell_fee: parseFees(fundSellFees) });

    const holdingInputs = () => Object.fromEntries(
        Object.entries(initialHoldings)
            .map(([code, value]) => [code, parseFloat(value)])
            .filter(([, value]) => Number.isFinite(value))
    );

    const hasAssets = fundCodes.length > 0;
    const hasAnalysis = Boolean(analysisResult);
    const hasReview = hasAnalysis || Boolean(confirmedPoint);
    const planInputs = hasTarget ? JSON.stringify({
        ...analysisSettings(),
        ...executionSettings(true),
        ...transactionFeeInputs(),
        weights: selectedPoint.weights,
        current_holdings: holdingInputs(),
        current_cash: parseFloat(currentCash) || 0,
        monthly_budget: parseFloat(monthlyInvestment) || 0
    }) : null;
    const isCurrentPlan = Boolean(submittedPlan && submittedPlan.inputs === planInputs);
    const hasRecommendation = isCurrentPlan && Boolean(recommendationResult);

    useEffect(() => {
        onProgressChange?.({
            hasAssets, hasReview, hasTarget, hasConfirmedTarget, hasRecommendation,
            activeView, monthlyStep, goalStep
        });
    }, [onProgressChange, hasAssets, hasReview, hasTarget, hasConfirmedTarget, hasRecommendation, activeView, monthlyStep, goalStep]);

    const runAnalysisWithProxies = async (nextProxies, relationships = fundSubstituteFor, advanceToStep2 = false) => {
        const revision = ++analysisRevision.current;
        backtestRevision.current++;
        const researchSettings = {
            ...analysisSettings(relationships),
            history_proxies: activeHistoryProxiesPayload(nextProxies, relationships)
        };
        const compatible = confirmedPoint && !targetProblem(confirmedPoint, fundCodes, relationships, t);
        setTargetPreview(null);
        setTargetNotice('');
        setLoading(prev => ({ ...prev, analysis: true, strategy: false }));
        setError(null);
        setAnalysisResult(null);
        setStrategyResult(null);
        if (advanceToStep2) setGoalStep(2);

        try {
            const result = await postPortfolioRequest('analyze', {
                ...researchSettings,
                target_weights: compatible && Object.keys(confirmedPoint.weights).every(code => fundCodes.includes(code))
                    ? confirmedPoint.weights : undefined,
                start_date: startDate,
                end_date: endDate
            });
            if (analysisRevision.current !== revision) return;
            rememberFundNames(result.fund_names);
            setAnalysisResult(result);
            if (compatible) {
                setConfirmedPoint({ ...confirmedPoint, return: null, risk: null });
            } else {
                const candidates = result.target_candidates;
                const initialTarget = candidates
                    ? (candidates.default_candidate_id ? candidates.candidates?.[candidates.default_candidate_id] : null)
                    : (getRecommendedFrontierPoint(result) ?? (confirmedPoint ? result.fallback_target : null));
                if (initialTarget && !targetProblem(initialTarget, fundCodes, relationships, t)) {
                    setTargetPreview({ point: initialTarget, undo: false });
                }
            }
        } catch (err) {
            if (analysisRevision.current === revision) setError(err.message);
        } finally {
            if (analysisRevision.current === revision) setLoading(prev => ({ ...prev, analysis: false }));
        }
    };

    const handleAnalysisSubmit = async e => {
        e?.preventDefault?.();
        clearAnalysisOutputs();
        const revision = ++analysisRevision.current;
        if (activeView === 'goal' && goalStep === 1) {
            setLoading(prev => ({ ...prev, analysis: true }));
            setError(null);
            try {
                const checkPayload = {
                    ...analysisSettings(fundSubstituteFor),
                    history_proxies: activeHistoryProxiesPayload(fundHistoryProxies, fundSubstituteFor),
                    start_date: startDate,
                    end_date: endDate
                };
                const check = await postPortfolioRequest('check_history', checkPayload);
                if (analysisRevision.current !== revision) return;
                rememberFundNames(check.fund_names);
                const actionable = getActionableProxyFunds(check.history_window);
                if (actionable.length > 0) {
                    setPendingHistoryCheck({ historyWindow: check.history_window, funds: actionable });
                    setLoading(prev => ({ ...prev, analysis: false }));
                    return;
                }
            } catch {
                // Fall through to full analysis so real errors surface consistently.
            }
        }
        return runAnalysisWithProxies(fundHistoryProxies, fundSubstituteFor, activeView === 'goal');
    };

    const onApplyHistoryProxiesBatch = entries => {
        const next = { ...fundHistoryProxies };
        (entries || []).forEach(({ fundCode, proxyCode, source = 'auto' }) => {
            if (fundCode && proxyCode) next[fundCode] = { proxy_code: proxyCode, source };
        });
        saveHistoryProxies(next);
        setPendingHistoryCheck(null);
        return runAnalysisWithProxies(next, fundSubstituteFor, activeView === 'goal');
    };

    const onSkipHistoryProxyPrecheck = () => {
        setPendingHistoryCheck(null);
        return runAnalysisWithProxies(fundHistoryProxies, fundSubstituteFor, activeView === 'goal');
    };

    const handleSubstituteForChange = (code, primary, refresh = false) => {
        const next = { ...fundSubstituteFor };
        if (primary) next[code] = primary;
        else delete next[code];
        const proxies = activeHistoryProxiesPayload(fundHistoryProxies, next);
        saveHistoryProxies(proxies);
        setFundSubstituteFor(next);
        localStorage.setItem('fundSubstituteFor', JSON.stringify(next));
        if (refresh) runAnalysisWithProxies(proxies, next, false);
        else clearAnalysisOutputs();
    };

    const onBindHistoryProxy = (fundCode, proxyCode, source = 'auto') => {
        const next = { ...fundHistoryProxies, [fundCode]: { proxy_code: proxyCode, source } };
        saveHistoryProxies(next);
        runAnalysisWithProxies(next, fundSubstituteFor, false);
    };

    const onRemoveHistoryProxy = fundCode => {
        const next = { ...fundHistoryProxies };
        delete next[fundCode];
        saveHistoryProxies(next);
        runAnalysisWithProxies(next, fundSubstituteFor, false);
    };

    const handleRunBacktest = async () => {
        if (!hasTarget || !planInputs || loading.strategy) return;
        const revision = ++backtestRevision.current;
        setError(null);
        setLoading(prev => ({ ...prev, strategy: true }));
        const researchSettings = { ...analysisSettings(), history_proxies: activeHistoryProxiesPayload() };

        try {
            const basePayload = {
                ...researchSettings,
                ...executionSettings(),
                ...transactionFeeInputs(),
                weights: selectedPoint.weights,
                start_date: analysisResult?.history_window?.requested_start_date ?? analysisResult?.backtest_period?.start_date ?? startDate,
                end_date: analysisResult?.history_window?.requested_end_date ?? analysisResult?.backtest_period?.end_date ?? endDate,
                monthly_investment: parseFloat(monthlyInvestment) || 0
            };

            const [reference, actual] = await Promise.all([
                postPortfolioRequest('backtest_strategies', {
                    ...basePayload, initial_holdings: {}, initial_cash: 0, include_walk_forward: false
                }),
                postPortfolioRequest('backtest_strategies', {
                    ...basePayload, initial_holdings: holdingInputs(),
                    initial_cash: parseFloat(currentCash) || 0, include_walk_forward: true
                })
            ]);

            if (backtestRevision.current !== revision) return;
            setStrategyResult({
                ...actual,
                inputs: planInputs,
                ideal_fixed_target: reference.fixed_target,
                actual_fixed_target: actual.fixed_target
            });
        } catch (err) {
            if (backtestRevision.current === revision) setError(err.message);
        } finally {
            if (backtestRevision.current === revision) setLoading(prev => ({ ...prev, strategy: false }));
        }
    };

    const handleStrategySubmit = async () => {
        if (!planInputs || loading.recommendation) return;
        if (String(monthlyInvestment ?? '').trim() === '') {
            setBudgetError(t('monthly_budget_required'));
            setMonthlyStep(1);
            return;
        }
        setBudgetError('');
        setError(null);
        setRecommendationResult(null);
        setCheckedActions({});
        const submission = { inputs: planInputs, target: selectedPoint, names: fundNames };
        activeSubmission.current = submission;
        setSubmittedPlan(submission);
        setMonthlyStep(3);
        setLoading(prev => ({ ...prev, recommendation: true }));
        try {
            const result = await postPortfolioRequest('current_recommendation', JSON.parse(submission.inputs));
            if (activeSubmission.current !== submission) return;
            setRecommendationResult(result);
            rememberFundNames(result.fund_names);
            setAgentBinding(bindRecommendation(submission, result));
        } catch (err) {
            if (activeSubmission.current === submission) setError(err.message);
        } finally {
            if (activeSubmission.current === submission) setLoading(prev => ({ ...prev, recommendation: false }));
        }
    };

    const handleExport = () => {
        if (!hasRecommendation) return;
        const { current_holdings, current_cash } = JSON.parse(submittedPlan.inputs);
        downloadPortfolioReport({
            language, selectedPoint: submittedPlan.target, fundNames, recommendationResult,
            initialHoldings: current_holdings, currentCash: current_cash,
            analysisHistoryWindow: analysisResult?.history_window,
            backtestHistoryWindow: strategyResult?.inputs === planInputs ? strategyResult.history_window : null
        });
    };

    const previewTarget = (point, undo = false) => {
        if (!point) return;
        const problem = problemWith(point);
        setError(problem || null);
        if (problem) { setTargetPreview(null); return; }
        if (hasConfirmedTarget && sameTargetWeights(selectedPoint, point)) {
            setTargetPreview(null);
            return;
        }
        setTargetNotice('');
        setTargetPreview({ point, undo });
    };

    const confirmTargetChange = () => {
        if (!targetPreview || loading.analysis || loading.strategy || loading.recommendation) return;
        const next = targetPreview.point;
        const problem = problemWith(next);
        if (problem) { setError(problem); setTargetPreview(null); return; }
        const previous = targetPreview.undo ? null : confirmedPoint;
        if (previous) localStorage.setItem('previousConfirmedTarget', JSON.stringify(previous));
        else localStorage.removeItem('previousConfirmedTarget');
        localStorage.setItem('confirmedTarget', JSON.stringify(next));
        setPreviousTarget(previous);
        setConfirmedPoint(next);
        setTargetPreview(null);
        setTargetNotice('target_switch_done');
        setStrategyResult(null);
        setRecommendationResult(null);
        setCheckedActions({});
        activeSubmission.current = null;
        setSubmittedPlan(null);
        setBudgetError('');
    };

    const toggleActionChecked = key => {
        setCheckedActions(prev => ({ ...prev, [key]: !prev[key] }));
    };

    const openHome = () => { setError(null); setActiveView('home'); };
    const openMonthly = (step = 1) => { setError(null); setActiveView('monthly'); setMonthlyStep(step); };
    const openGoal = (step = 1) => { setError(null); setActiveView('goal'); setGoalStep(step); };
    const openResearch = () => { setError(null); setActiveView('research'); };

    const canUndoTarget = previousTarget && !problemWith(previousTarget) && !sameTargetWeights(previousTarget, selectedPoint);
    const historyActions = {
        fundCodes, fundNames, substitutes: fundSubstituteFor, onBindHistoryProxy, onRemoveHistoryProxy,
        onBindHistoryProxiesBatch: onApplyHistoryProxiesBatch,
        onSubstituteChange: (code, primary) => handleSubstituteForChange(code, primary, true)
    };

    const settings = {
        rebalanceEnabled, setRebalanceEnabled, rebalanceTrimMode, setRebalanceTrimMode,
        showAdvancedParams, setShowAdvancedParams, minimumCashReserve, setMinimumCashReserve,
        availableCash, setAvailableCash, pendingProceeds, setPendingProceeds,
        exceptionCodes, pendingSells, setPendingSells, redemptionLimits, setRedemptionLimits,
        updateException, removeException, setAddedExceptionCodes, plannedPurchaseDays,
        setPlannedPurchaseDays, planningPeriodDays, setPlanningPeriodDays, rebalanceBand,
        setRebalanceBand, estimationWindow, setEstimationWindow, enableCvarConstraint,
        setEnableCvarConstraint, cvarConfidence, setCvarConfidence, cvarLimit, setCvarLimit,
        riskHorizonDays, setRiskHorizonDays, enableDrawdownConstraint, setEnableDrawdownConstraint,
        maxDrawdownLimit, setMaxDrawdownLimit
    };

    return {
        activeView, setActiveView, monthlyStep, setMonthlyStep, goalStep, setGoalStep,
        openHome, openMonthly, openGoal, openResearch,
        fundCodes, fundNames, fundFees, fundBuyFees, fundSellFees, fundInvestmentLimits,
        fundSubstituteFor, fundHistoryProxies, fundAssetCategories, startDate, endDate,
        analysisResult, pendingHistoryCheck, confirmedPoint, selectedPoint, incompatibility, hasAssets, hasAnalysis,
        hasReview, hasTarget, hasConfirmedTarget, targetPreview, setTargetPreview,
        previousTarget, targetNotice, canUndoTarget,
        monthlyInvestment, setMonthlyInvestment, initialHoldings, currentCash, setCurrentCash,
        strategyResult, recommendationResult, submittedPlan, planInputs, isCurrentPlan, hasRecommendation,
        checkedActions, toggleActionChecked, agentBinding, error, loading, budgetError,
        settings, historyActions,
        handleAddFundCode, handleRemoveAsset, handleFeeChange, handleBuyFeeChange, handleSellFeeChange,
        handleInvestmentLimitChange, handleAssetCategoryChange, handleSubstituteForChange,
        onBindHistoryProxy, onApplyHistoryProxiesBatch, onSkipHistoryProxyPrecheck, onRemoveHistoryProxy, handleHoldingChange, handleClearStoredHolding, handleApplyHoldingsImport,
        updateBacktestDate, handleAnalysisSubmit, handleStrategySubmit, handleRunBacktest,
        handleExport, previewTarget, confirmTargetChange
    };
}
