import AgentDrawer from './components/agent/AgentDrawer';
import { bindRecommendation } from './components/agent/AgentContextBuilder';
import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useLanguage } from './LanguageContext';
import { downloadPortfolioReport } from './exportPortfolioReport';
import { getISODate, getStoredNumber, getStoredPercentWithLegacyRatioSupport, sanitizeLegacyHoldings, buildAssetCategoriesPayload, buildSubstituteForPayload, getRecommendedFrontierPoint } from './portfolioViewUtils';
import MonthlyRecommendation from './MonthlyRecommendation';
import { sameTargetWeights } from './TargetChangePreview';
import AssetSetupSection from './components/AssetSetupSection';
import FrontierSection from './components/FrontierSection';
import HoldingsBudgetSection from './components/HoldingsBudgetSection';
import BacktestSection from './components/BacktestSection';

const getStoredJson = (key, fallback) => {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch { return fallback; }
};

const parseOr = (value, fallback, parse = parseFloat) => {
    const parsed = parse(value);
    return Number.isNaN(parsed) ? fallback : parsed;
};

const parseFees = values => Object.fromEntries(
    Object.entries(values).map(([code, value]) => [code, parseOr(value, 0) / 100])
);

function targetProblem(point, fundCodes, substitutes, t) {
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

async function postPortfolioRequest(endpoint, payload) {
    const response = await fetch(`/api/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    if (!response.ok) throw new Error((await response.json()).detail);
    return response.json();
}

function PortfolioOptimizer({ onProgressChange }) {
    const { t, language } = useLanguage();
    const [fundCodes, setFundCodes] = useState(() => getStoredJson('fundCodes', []));
    const [fundFees, setFundFees] = useState(() => getStoredJson('fundFees', {}));
    const [fundBuyFees, setFundBuyFees] = useState(() => getStoredJson('fundBuyFees', {}));
    const [fundSellFees, setFundSellFees] = useState(() => getStoredJson('fundSellFees', {}));
    const [fundInvestmentLimits, setFundInvestmentLimits] = useState(() => getStoredJson('fundInvestmentLimits', {}));
    const [fundSubstituteFor, setFundSubstituteFor] = useState(() => getStoredJson('fundSubstituteFor', {}));
    const [fundHistoryProxies, setFundHistoryProxies] = useState(() => getStoredJson('fundHistoryProxies', {}));
    const activeHistoryProxiesPayload = (proxies = fundHistoryProxies, relationships = fundSubstituteFor) =>
        Object.fromEntries(Object.entries(proxies).filter(([code]) => fundCodes.includes(code) && !relationships[code]));
    const saveHistoryProxies = next => {
        setFundHistoryProxies(next);
        localStorage.setItem('fundHistoryProxies', JSON.stringify(next));
    };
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
    // A restored account gets missing names from its monthly response. Newly added funds still use the lookup.
    const [restoredCodes] = useState(() => new Set(hasConfirmedTarget ? fundCodes : []));
    const [targetPreview, setTargetPreview] = useState(null);
    const [previousTarget, setPreviousTarget] = useState(() => getStoredJson('previousConfirmedTarget', null));
    const [targetNotice, setTargetNotice] = useState('');
    const [monthlyInvestment, setMonthlyInvestment] = useState(() => localStorage.getItem('monthlyInvestment') || '');
    const [initialHoldings, setInitialHoldings] = useState(() => sanitizeLegacyHoldings(getStoredJson('initialHoldings', {})));
    const [currentCash, setCurrentCash] = useState(() => localStorage.getItem('currentCash') || '');

    // Advanced Strategy Parameters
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
    const [pendingSells, setPendingSells] = useState(() => JSON.parse(localStorage.getItem('pendingSells') || '{}'));
    const [redemptionLimits, setRedemptionLimits] = useState(() => JSON.parse(localStorage.getItem('redemptionLimits') || '{}'));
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

    const executionSettings = (live = false) => ({
        rebalance_enabled: rebalanceEnabled,
        rebalance_trim_mode: rebalanceTrimMode,
        rebalance_band: Number(rebalanceBand) / 100,
        available_existing_cash: Number(availableCash),
        redemption_limits: Object.fromEntries(Object.entries(redemptionLimits).filter(([, v]) => v !== '').map(([c, v]) => [c, Number(v)])),
        ...(live ? {
            pending_sale_proceeds: Number(pendingProceeds),
            pending_sell_amounts: Object.fromEntries(Object.entries(pendingSells).filter(([, v]) => v !== '').map(([c, v]) => [c, Number(v)])),
        } : {})
    });
    const [minimumCashReserve, setMinimumCashReserve] = useState(() => getStoredNumber('minimumCashReserve', 0));
    const [enableCvarConstraint, setEnableCvarConstraint] = useState(() => {
        const saved = localStorage.getItem('enableCvarConstraint');
        return saved === null ? true : JSON.parse(saved);
    });
    const [cvarConfidence, setCvarConfidence] = useState(() => getStoredPercentWithLegacyRatioSupport('cvarConfidence', 95)); // pct
    const [cvarLimit, setCvarLimit] = useState(() => getStoredPercentWithLegacyRatioSupport('cvarLimit', 8)); // pct
    const [riskHorizonDays, setRiskHorizonDays] = useState(() => getStoredNumber('riskHorizonDays', 21));
    const [enableDrawdownConstraint, setEnableDrawdownConstraint] = useState(() => {
        const saved = localStorage.getItem('enableDrawdownConstraint');
        return saved === null ? true : JSON.parse(saved);
    });
    const [maxDrawdownLimit, setMaxDrawdownLimit] = useState(() => getStoredPercentWithLegacyRatioSupport('maxDrawdownLimit', 20)); // pct
    const [planningPeriodDays, setPlanningPeriodDays] = useState(() => getStoredNumber('planningPeriodDays', 30));
    const [plannedPurchaseDays, setPlannedPurchaseDays] = useState(
        () => getStoredNumber('estimatedTradingDays', 21)
    );
    const [strategyResult, setStrategyResult] = useState(null);
    const [recommendationResult, setRecommendationResult] = useState(null);
    const [submittedPlan, setSubmittedPlan] = useState(null);
    const activeSubmission = useRef(null);
    const analysisRevision = useRef(0);
    const backtestRevision = useRef(0);
    const [agentBinding, setAgentBinding] = useState(null);
    const [error, setError] = useState(null);
    const [loading, setLoading] = useState({ analysis: false, strategy: false, recommendation: false });
    const [budgetError, setBudgetError] = useState('');
    const [showPortfolioDetails, setShowPortfolioDetails] = useState(false);

    const clearAnalysisOutputs = () => {
        analysisRevision.current++;
        backtestRevision.current++;
        setLoading(prev => ({ ...prev, analysis: false, strategy: false }));
        setAnalysisResult(null);
        setTargetPreview(null);
        setTargetNotice('');
        setStrategyResult(null);
        setRecommendationResult(null);
        activeSubmission.current = null;
        setSubmittedPlan(null);
        setShowPortfolioDetails(false);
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
                if (cancelled) return;
                rememberFundNames(result.fund_names);
            })
            .catch(() => {
                // Name lookup is helpful metadata and must not block portfolio setup.
            });
        return () => { cancelled = true; };
    }, [fundCodes, fundNames, restoredCodes, rememberFundNames]);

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

    const handleRemoveAsset = (codeToRemove) => {
        clearAnalysisOutputs();
        const proxies = { ...fundHistoryProxies };
        delete proxies[codeToRemove];
        saveHistoryProxies(proxies);
        const newFundCodes = fundCodes.filter(code => code !== codeToRemove);
        const newFundFees = { ...fundFees };
        const newFundInvestmentLimits = { ...fundInvestmentLimits };
        const newFundAssetCategories = { ...fundAssetCategories };
        const newSubstituteFor = Object.fromEntries(
            Object.entries(fundSubstituteFor).filter(
                ([substitute, primary]) => substitute !== codeToRemove && primary !== codeToRemove
            )
        );
        delete newFundFees[codeToRemove];
        delete newFundInvestmentLimits[codeToRemove];
        delete newFundAssetCategories[codeToRemove];
        setFundCodes(newFundCodes);
        setFundFees(newFundFees);
        setFundInvestmentLimits(newFundInvestmentLimits);
        setFundAssetCategories(newFundAssetCategories);
        setFundSubstituteFor(newSubstituteFor);
        localStorage.setItem('fundCodes', JSON.stringify(newFundCodes));
        localStorage.setItem('fundFees', JSON.stringify(newFundFees));
        localStorage.setItem('fundInvestmentLimits', JSON.stringify(newFundInvestmentLimits));
        localStorage.setItem('fundAssetCategories', JSON.stringify(newFundAssetCategories));
        localStorage.setItem('fundSubstituteFor', JSON.stringify(newSubstituteFor));
    };

    const handleFeeChange = (code, fee) => {
        const newFundFees = { ...fundFees, [code]: fee };
        setFundFees(newFundFees);
        localStorage.setItem('fundFees', JSON.stringify(newFundFees));
    };

    const handleBuyFeeChange = (code, fee) => {
        const newFees = { ...fundBuyFees, [code]: fee };
        setFundBuyFees(newFees);
        localStorage.setItem('fundBuyFees', JSON.stringify(newFees));
    };

    const handleSellFeeChange = (code, fee) => {
        const newFees = { ...fundSellFees, [code]: fee };
        setFundSellFees(newFees);
        localStorage.setItem('fundSellFees', JSON.stringify(newFees));
    };

    const handleInvestmentLimitChange = (code, field, value) => {
        const newLimits = {
            ...fundInvestmentLimits,
            [code]: {
                ...(fundInvestmentLimits[code] || {}),
                [field]: value
            }
        };
        setFundInvestmentLimits(newLimits);
        localStorage.setItem('fundInvestmentLimits', JSON.stringify(newLimits));
    };

    const handleAssetCategoryChange = (code, category) => {
        const newCategories = { ...fundAssetCategories, [code]: category };
        clearAnalysisOutputs();
        setFundAssetCategories(newCategories);
        localStorage.setItem('fundAssetCategories', JSON.stringify(newCategories));
    };

    const handleSubstituteForChange = (code, primary, refresh = false) => {
        const newRelationships = { ...fundSubstituteFor };
        if (primary) {
            newRelationships[code] = primary;
        } else {
            delete newRelationships[code];
        }
        const proxies = activeHistoryProxiesPayload(fundHistoryProxies, newRelationships);
        saveHistoryProxies(proxies);
        setFundSubstituteFor(newRelationships);
        localStorage.setItem('fundSubstituteFor', JSON.stringify(newRelationships));
        if (refresh) runAnalysisWithProxies(proxies, newRelationships);
        else clearAnalysisOutputs();
    };

    const onBindHistoryProxy = (fundCode, proxyCode, source = 'auto') => {
        const next = { ...fundHistoryProxies, [fundCode]: { proxy_code: proxyCode, source } };
        saveHistoryProxies(next);
        runAnalysisWithProxies(next);
    };

    const onRemoveHistoryProxy = fundCode => {
        const next = { ...fundHistoryProxies };
        delete next[fundCode];
        saveHistoryProxies(next);
        runAnalysisWithProxies(next);
    };

    const buildFundInvestmentLimitsPayload = () => {
        return Object.entries(fundInvestmentLimits).reduce((acc, [code, limits]) => {
            const dailyLimit = parseFloat(limits?.daily_limit);
            const monthlyLimit = parseFloat(limits?.monthly_limit);
            const parsed = {};
            if (!Number.isNaN(dailyLimit) && dailyLimit >= 0) parsed.daily_limit = dailyLimit;
            if (!Number.isNaN(monthlyLimit) && monthlyLimit >= 0) parsed.monthly_limit = monthlyLimit;
            if (Object.keys(parsed).length > 0) acc[code] = parsed;
            return acc;
        }, {});
    };

    const handleHoldingChange = (code, value) => {
        const newHoldings = { ...initialHoldings, [code]: value };
        setInitialHoldings(newHoldings);
        localStorage.setItem('initialHoldings', JSON.stringify(newHoldings));
    };

    const handleClearStoredHolding = (code) => {
        const newHoldings = { ...initialHoldings };
        delete newHoldings[code];
        setInitialHoldings(newHoldings);
        localStorage.setItem('initialHoldings', JSON.stringify(newHoldings));
        setStrategyResult(null);
        setRecommendationResult(null);
    };

    const updateBacktestDate = (field, value) => {
        clearAnalysisOutputs();
        if (field === 'startDate') setStartDate(value);
        else setEndDate(value);
        localStorage.setItem(field, value);
    };

    const analysisSettings = (relationships = fundSubstituteFor) => ({
        fund_codes: fundCodes,
        fund_fees: parseFees(fundFees),
        asset_categories: buildAssetCategoriesPayload(fundCodes, fundAssetCategories),
        substitute_for: buildSubstituteForPayload(fundCodes, relationships),
        planning_period_days: Number(planningPeriodDays) || 30,
        planned_purchase_days: Number(plannedPurchaseDays) || 21,
        strategy_mode: 'fixed_weight',
        estimation_window: parseOr(estimationWindow, 36, value => parseInt(value, 10)),
        minimum_cash_reserve: parseOr(minimumCashReserve, 0),
        enable_cvar_constraint: enableCvarConstraint,
        cvar_confidence: parseOr(cvarConfidence, 95) / 100,
        cvar_limit: parseOr(cvarLimit, 8) / 100,
        risk_horizon_days: parseOr(riskHorizonDays, 21, value => parseInt(value, 10)),
        enable_drawdown_constraint: enableDrawdownConstraint,
        max_drawdown_limit: parseOr(maxDrawdownLimit, 20) / 100,
        fund_investment_limits: buildFundInvestmentLimitsPayload()
    });

    const transactionFeeInputs = () => ({ buy_fee: parseFees(fundBuyFees), sell_fee: parseFees(fundSellFees) });

    const holdingInputs = () => Object.fromEntries(
        Object.entries(initialHoldings)
            .map(([code, value]) => [code, parseFloat(value)])
            .filter(([, value]) => Number.isFinite(value))
    );

    const hasAssets = fundCodes.length > 0;
    const hasAnalysis = Boolean(analysisResult);
    const hasReview = hasAnalysis || Boolean(confirmedPoint);
    const openSavedBudget = useRef(hasConfirmedTarget);
    useEffect(() => {
        if (openSavedBudget.current) {
            openSavedBudget.current = false;
            const holdings = document.getElementById('step-holdings');
            holdings?.focus({ preventScroll: true });
            holdings?.scrollIntoView?.({ block: 'start' });
        }
    }, []);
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
        onProgressChange?.({ hasAssets, hasReview, hasTarget, hasConfirmedTarget, hasRecommendation });
    }, [onProgressChange, hasAssets, hasReview, hasTarget, hasConfirmedTarget, hasRecommendation]);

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

    const handleAnalysisSubmit = e => {
        e.preventDefault();
        clearAnalysisOutputs();
        return runAnalysisWithProxies(fundHistoryProxies, fundSubstituteFor, false);
    };

    const runAnalysisWithProxies = async (nextProxies, relationships = fundSubstituteFor, refreshBacktest = true) => {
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

        try {
            const result = await postPortfolioRequest('analyze', {
                ...researchSettings,
                // Strategic analysis can compare only the requested fund series. Monthly execution also accepts RiskFree.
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
                const initialTarget = candidates?.candidates[candidates.default_candidate_id]
                    ?? getRecommendedFrontierPoint(result) ?? (confirmedPoint ? result.fallback_target : null);
                if (initialTarget && !targetProblem(initialTarget, fundCodes, relationships, t)) setTargetPreview({ point: initialTarget, undo: false });
            }
            setShowPortfolioDetails(false);
            if (refreshBacktest && compatible && planInputs && monthlyInvestment && result.analysis_status !== 'target_only_fallback') {
                const inputs = JSON.stringify({ ...JSON.parse(planInputs), substitute_for: researchSettings.substitute_for });
                runBacktests(confirmedPoint.weights, inputs, researchSettings, result);
            }
        } catch (err) {
            if (analysisRevision.current === revision) setError(err.message);
        } finally {
            if (analysisRevision.current === revision) setLoading(prev => ({ ...prev, analysis: false }));
        }
    };

    const runBacktests = async (weights, inputs, researchSettings, analysis) => {
        const revision = ++backtestRevision.current;
        setLoading(prev => ({ ...prev, strategy: true }));

        try {
            const basePayload = {
                ...researchSettings,
                ...executionSettings(),
                ...transactionFeeInputs(),
                weights,
                start_date: analysis.history_window?.requested_start_date ?? analysis.backtest_period.start_date,
                end_date: analysis.history_window?.requested_end_date ?? analysis.backtest_period.end_date,
                monthly_investment: parseFloat(monthlyInvestment)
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
                inputs,
                ideal_fixed_target: reference.fixed_target,
                actual_fixed_target: actual.fixed_target
            });
        } catch (err) {
            if (backtestRevision.current === revision) setError(err.message);
        } finally {
            if (backtestRevision.current === revision) setLoading(prev => ({ ...prev, strategy: false }));
        }
    };

    const getRecommendation = async submission => {
        setLoading(prev => ({ ...prev, recommendation: true }));
        try {
            const result = await postPortfolioRequest('current_recommendation', JSON.parse(submission.inputs));
            if (activeSubmission.current !== submission) return;
            setRecommendationResult(result);
            rememberFundNames(result.fund_names);
            setAgentBinding(bindRecommendation(submission, result));
        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(prev => ({ ...prev, recommendation: false }));
        }
    };

    const handleStrategySubmit = async () => {
        if (!planInputs || loading.strategy || loading.recommendation) return;
        if (!monthlyInvestment) {
            setBudgetError(t('monthly_budget_required'));
            return;
        }
        setBudgetError('');
        setError(null);
        setStrategyResult(null);
        setRecommendationResult(null);
        const submission = { inputs: planInputs, target: selectedPoint, names: fundNames };
        activeSubmission.current = submission;
        setSubmittedPlan(submission);
        if (!analysisResult || analysisResult.analysis_status === 'target_only_fallback') {
            await getRecommendation(submission);
        } else {
            const researchSettings = { ...analysisSettings(), history_proxies: activeHistoryProxiesPayload() };
            await Promise.all([runBacktests(selectedPoint.weights, planInputs, researchSettings, analysisResult), getRecommendation(submission)]);
        }
    };

    const previewTarget = (point, undo = false) => {
        if (!point) return;
        const problem = problemWith(point);
        setError(problem || null);
        if (problem) {
            setTargetPreview(null);
            return;
        }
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
        if (problem) {
            setError(problem);
            setTargetPreview(null);
            return;
        }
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
        activeSubmission.current = null;
        setSubmittedPlan(null);
        setBudgetError('');
    };

    const canUndoTarget = previousTarget && !problemWith(previousTarget) && !sameTargetWeights(previousTarget, selectedPoint);
    const historyActions = {
        fundCodes, fundNames, substitutes: fundSubstituteFor, onBindHistoryProxy, onRemoveHistoryProxy,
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

    return (
        <div className="portfolio-optimizer">
            <AgentDrawer workbench={{ fundCodes, fundNames, fundAssetCategories, fundSubstituteFor,
                confirmedPoint, analysisResult, strategyResult, recommendationResult, submittedPlan, binding: agentBinding,
                planInputs, isCurrentPlan, targetPreview, monthlyInvestment, currentCash, availableCash, minimumCashReserve }} />
            <AssetSetupSection
                fundCodes={fundCodes} fundNames={fundNames} fundFees={fundFees}
                fundBuyFees={fundBuyFees} fundSellFees={fundSellFees}
                fundAssetCategories={fundAssetCategories} fundSubstituteFor={fundSubstituteFor}
                fundHistoryProxies={fundHistoryProxies} onRemoveHistoryProxy={onRemoveHistoryProxy}
                fundInvestmentLimits={fundInvestmentLimits} startDate={startDate} endDate={endDate}
                onAdd={handleAddFundCode} onRemove={handleRemoveAsset} onCategoryChange={handleAssetCategoryChange}
                onSubstituteChange={handleSubstituteForChange} onBuyFeeChange={handleBuyFeeChange}
                onSellFeeChange={handleSellFeeChange} onFeeChange={handleFeeChange}
                onLimitChange={handleInvestmentLimitChange} onDateChange={updateBacktestDate}
                onSubmit={handleAnalysisSubmit} loading={loading.analysis}
            />
            {error && <div role="alert" className="inline-alert inline-alert-danger">{error}</div>}
            {loading.analysis && <LoadingPanel label={t('workbench_loading_analysis')} />}
            {hasReview && (
                <FrontierSection analysisResult={analysisResult} selectedPoint={selectedPoint} fundNames={fundNames} fundCodes={fundCodes}
                    incompatible={confirmedPoint ? incompatibility : ''} onReview={handleAnalysisSubmit}
                    onSubstituteChange={historyActions.onSubstituteChange} substitutes={fundSubstituteFor} historyActions={historyActions}
                    loading={loading} previousTarget={previousTarget} targetPreview={targetPreview} targetNotice={targetNotice}
                    previewTarget={previewTarget} confirmTargetChange={confirmTargetChange} hasConfirmedTarget={hasConfirmedTarget}
                    cancelPreview={() => setTargetPreview(null)} canUndoTarget={canUndoTarget}
                />
            )}
            {hasTarget && (
                <HoldingsBudgetSection analysisResult={analysisResult} selectedPoint={selectedPoint}
                    fundCodes={fundCodes} fundNames={fundNames} fundAssetCategories={fundAssetCategories}
                    initialHoldings={initialHoldings} currentCash={currentCash} setCurrentCash={setCurrentCash}
                    monthlyInvestment={monthlyInvestment} setMonthlyInvestment={setMonthlyInvestment}
                    handleHoldingChange={handleHoldingChange} handleClearStoredHolding={handleClearStoredHolding}
                    showPortfolioDetails={showPortfolioDetails} setShowPortfolioDetails={setShowPortfolioDetails}
                    settings={settings} handleStrategySubmit={handleStrategySubmit} loading={loading} budgetError={budgetError}
                />
            )}
            {hasTarget && submittedPlan && !isCurrentPlan && (
                <p className="state-notice state-caution" role="status">{t('workbench_plan_stale')}</p>
            )}
            {isCurrentPlan && loading.recommendation && <LoadingPanel label={t('workbench_loading_recommendation')} />}
            {hasRecommendation && <MonthlyRecommendation recommendationResult={recommendationResult} onExport={handleExport} />}
            {loading.strategy && <LoadingPanel label={t('workbench_loading_backtest')} />}
            {strategyResult && strategyResult.inputs === planInputs && <BacktestSection strategyResult={strategyResult}
                fundNames={fundNames} historyActions={historyActions} />}
        </div>
    );
}

function LoadingPanel({ label }) {
    return (
        <div className="loading-panel" role="progressbar" aria-label={label}>
            <span>{label}</span>
            <div aria-hidden="true"><i /><i /><i /></div>
        </div>
    );
}

export default PortfolioOptimizer;
export { sanitizeLegacyHoldings, buildAssetCategoriesPayload, buildSubstituteForPayload, getRecommendedFrontierPoint, getRecommendationEvidence } from './portfolioViewUtils';
