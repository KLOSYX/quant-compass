import { ASSET_CATEGORY_OPTIONS } from '../portfolioViewUtils';

const toMoneyString = value => {
    const num = Number(value);
    if (!Number.isFinite(num) || num <= 0) return '0';
    return Number(num.toFixed(2)).toString();
};

export function buildHoldingsImportUpdate(currentState, importPlan) {
    const {
        fundCodes = [],
        fundNames = {},
        fundAssetCategories = {},
        fundFees = {},
        fundInvestmentLimits = {},
        initialHoldings = {},
        currentCash = ''
    } = currentState;

    const nextInitialHoldings = { ...initialHoldings };
    const nextFundCodes = [...fundCodes];
    const nextFundNames = { ...fundNames };
    const nextFundAssetCategories = { ...fundAssetCategories };
    const nextFundFees = { ...fundFees };
    const nextFundInvestmentLimits = { ...fundInvestmentLimits };
    const addedCodes = [];

    const importedCodes = new Set();
    for (const entry of importPlan.fundEntries || []) {
        const code = String(entry.code || '').trim();
        if (!code || code === 'Cash' || code === 'PendingCash') continue;
        importedCodes.add(code);
        nextInitialHoldings[code] = toMoneyString(entry.amount);
        if (entry.name) {
            nextFundNames[code] = entry.name;
        }
        if (entry.addToPool && code !== 'RiskFree' && !nextFundCodes.includes(code)) {
            nextFundCodes.push(code);
            addedCodes.push(code);
            const cat = ASSET_CATEGORY_OPTIONS.includes(entry.assetCategory) ? entry.assetCategory : 'other';
            nextFundAssetCategories[code] = cat;
            if (!(code in nextFundFees)) nextFundFees[code] = '';
            if (!(code in nextFundInvestmentLimits)) {
                nextFundInvestmentLimits[code] = { daily_limit: '', monthly_limit: '' };
            }
        }
    }

    if (Number.isFinite(importPlan.riskFreeAmount) && importPlan.riskFreeAmount >= 0) {
        importedCodes.add('RiskFree');
        nextInitialHoldings.RiskFree = toMoneyString(importPlan.riskFreeAmount);
    }

    for (const [code, decision] of Object.entries(importPlan.unmatchedDecisions || {})) {
        if (decision === 'zero' && !importedCodes.has(code)) {
            nextInitialHoldings[code] = '0';
        }
    }

    const nextCurrentCash = importPlan.applyCash && Number.isFinite(importPlan.cashAmount)
        ? toMoneyString(importPlan.cashAmount)
        : currentCash;

    return {
        nextInitialHoldings,
        nextCurrentCash,
        nextFundCodes,
        nextFundNames,
        nextFundAssetCategories,
        nextFundFees,
        nextFundInvestmentLimits,
        addedCodes
    };
}

export function commitHoldingsImport(state, setters, importPlan) {
    const next = buildHoldingsImportUpdate(state, importPlan);
    setters.setInitialHoldings(next.nextInitialHoldings);
    localStorage.setItem('initialHoldings', JSON.stringify(next.nextInitialHoldings));
    if (next.nextCurrentCash !== state.currentCash) {
        setters.setCurrentCash(next.nextCurrentCash);
        localStorage.setItem('currentCash', next.nextCurrentCash);
    }
    if (next.addedCodes.length > 0) {
        setters.setFundCodes(next.nextFundCodes);
        setters.setFundAssetCategories(next.nextFundAssetCategories);
        setters.setFundFees(next.nextFundFees);
        setters.setFundInvestmentLimits(next.nextFundInvestmentLimits);
        localStorage.setItem('fundCodes', JSON.stringify(next.nextFundCodes));
        localStorage.setItem('fundAssetCategories', JSON.stringify(next.nextFundAssetCategories));
        localStorage.setItem('fundFees', JSON.stringify(next.nextFundFees));
        localStorage.setItem('fundInvestmentLimits', JSON.stringify(next.nextFundInvestmentLimits));
        setters.setAnalysisResult?.(null);
    }
    if (next.nextFundNames !== state.fundNames) {
        setters.setFundNames(next.nextFundNames);
        localStorage.setItem('fundNames', JSON.stringify(next.nextFundNames));
    }
    setters.setStrategyResult(null);
    setters.setRecommendationResult(null);
    return next;
}
