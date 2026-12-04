export const stages = ['assets', 'frontier', 'holdings_budget', 'recommendation', 'backtest'];
const hashPattern = /^[a-f0-9]{64}$/;
const numberOrNull = value => value == null || value === '' || !Number.isFinite(Number(value)) ? null : Number(value);

function assetsFrom(codes, names, categories, substitutes) {
    return [...new Set(codes)].map(code => ({
        code, name: names?.[code] || null, category: categories?.[code] || null,
        substitute_for: substitutes?.[code] || null
    }));
}

export function bindRecommendation(submission, result) {
    if (!hashPattern.test(result?.decision_hash || '')) return null;
    const request = JSON.parse(submission.inputs);
    const codes = [...request.fund_codes];
    if (Object.hasOwn(result.asset_categories || {}, 'RiskFree')) codes.push('RiskFree');
    return {
        submission, hash: result.decision_hash,
        meta: {assets: assetsFrom(codes, {...submission.names, ...result.fund_names},
            {...request.asset_categories, ...result.asset_categories}, request.substitute_for)}
    };
}

function backtestValues(result) {
    if (!result) return null;
    return Object.fromEntries(['total_invested', 'final_value', 'monthly_max_drawdown'].map(
        field => [field, numberOrNull(result[field])]
    ));
}

export function buildAgentContext(state) {
    const {fundCodes, fundNames, fundAssetCategories, fundSubstituteFor, confirmedPoint,
        analysisResult, strategyResult, recommendationResult, submittedPlan, binding, planInputs, isCurrentPlan} = state;
    const target = confirmedPoint?.weights || null;
    const codes = [...fundCodes];
    if (Object.hasOwn(target || {}, 'RiskFree') || Object.hasOwn(analysisResult?.asset_categories || {}, 'RiskFree')
        || (isCurrentPlan && Object.hasOwn(recommendationResult?.asset_categories || {}, 'RiskFree'))) {
        codes.push('RiskFree');
    }
    const assets = assetsFrom(codes, fundNames, fundAssetCategories, fundSubstituteFor);
    const current = Boolean(binding && submittedPlan === binding.submission && isCurrentPlan
        && binding.submission.inputs === planInputs && recommendationResult?.decision_hash === binding.hash);
    const plan = binding ? {status: current ? 'current' : 'stale', decision_hash: binding.hash, meta: binding.meta}
        : {status: 'missing', decision_hash: null, meta: null};
    const point = state.targetPreview?.point || confirmedPoint || analysisResult?.fallback_target;
    const period = analysisResult?.backtest_period;
    const inferStage = () => {
        if (state.activeView === 'research') return 'backtest';
        if (state.activeView === 'goal') return state.goalStep === 2 ? 'frontier' : 'assets';
        if (state.activeView === 'monthly') return state.monthlyStep === 3 && current ? 'recommendation' : 'holdings_budget';
        return strategyResult ? 'backtest' : current ? 'recommendation'
            : analysisResult && target ? 'holdings_budget' : analysisResult ? 'frontier' : 'assets';
    };
    const stage = inferStage();
    return {
        version: 1, language: state.language, stage, assets, confirmed_target_weights: target, plan,
        analysis: analysisResult ? {status: analysisResult.analysis_status || 'available',
            as_of: period?.end_date || null, candidate_count: analysisResult.efficient_frontier?.length || 0,
            selected_point: point?.weights ? {weights: point.weights, return: numberOrNull(point.return), risk: numberOrNull(point.risk)} : null} : null,
        budget: {monthly_budget: numberOrNull(state.monthlyInvestment), current_cash: numberOrNull(state.currentCash),
            available_existing_cash: numberOrNull(state.availableCash), minimum_cash_reserve: numberOrNull(state.minimumCashReserve)},
        backtest: strategyResult ? {status: isCurrentPlan ? 'current' : 'stale', start_date: period?.start_date || null,
            end_date: period?.end_date || null, reference: backtestValues(strategyResult.ideal_fixed_target),
            actual: backtestValues(strategyResult.actual_fixed_target)} : null
    };
}
