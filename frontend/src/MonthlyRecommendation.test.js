import React from 'react';
import { render, screen } from '@testing-library/react';
import MonthlyRecommendation from './MonthlyRecommendation';
import { LanguageProvider } from './LanguageContext';
import { strategyTranslations } from './i18n/strategyTranslations';
import { translations } from './i18n/translations';
import { createPortfolioReportHtml } from './exportPortfolioReport';

afterEach(() => localStorage.removeItem('appLanguage'));

test.each(['zh', 'en'])('uses per-exposure hold reasons in the trade table and export (%s)', language => {
    localStorage.setItem('appLanguage', language);
    const codes = [
        'hold_rebalance_disabled', 'hold_awaiting_existing_orders', 'hold_cash_repair_or_exit_first',
        'hold_no_allocatable_capital', 'hold_within_overweight_band', 'hold_planner_purchase_capacity_or_redemption_limited',
        'hold_planner_rounded_purchase_capacity_insufficient', 'hold_planner_rounded_sale_search_limit_reached',
        'hold_planner_no_post_fee_tracking_improvement', 'hold_planner_solver_fallback',
        'hold_planner_solver_residual_failed', 'hold_planner_triggered_generic'
    ];
    const recommendationResult = {
        rebalancing: { policy_decision: 'planner_unexecutable', status: 'rounded_sale_search_limit_reached' },
        fund_advice: [
            ...codes.map((reason_code, index) => ({ code: String(index), action: 'Hold', reason_code, reason: 'Server wording' })),
            { code: 'X', action: 'Hold', reason_code: 'hold_unknown', reason: 'New API reason' },
            { code: 'Y', action: 'Hold', reason: 'Legacy reason' }
        ]
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={recommendationResult} /></LanguageProvider>);
    screen.getByTestId('reconciliation-drawer').open = true;
    const html = createPortfolioReportHtml({ language, selectedPoint: { weights: { A: 1 } }, recommendationResult });
    for (const code of codes) {
        const key = `advice_reason_${code}`;
        expect(screen.getByRole('cell', { name: strategyTranslations[language][key] })).toBeVisible();
        expect(html).toContain(strategyTranslations[language][key]);
        if (language === 'en') expect(html).not.toContain(strategyTranslations.zh[key]);
    }
    for (const text of ['New API reason', 'Legacy reason']) {
        expect(screen.getByRole('cell', { name: text })).toBeVisible();
        expect(html).toContain(text);
    }
});

test('underweight-only breaches leave all exposures below the overweight sale trigger', () => {
    localStorage.setItem('appLanguage', 'en');
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={{ fund_advice: [],
        rebalancing: { policy_decision: 'policy_hold', status: 'within_band',
            max_deviation_after_new_money: 0.12, triggered_exposures: [] }
    }} /></LanguageProvider>);
    screen.getByTestId('reconciliation-drawer').open = true;
    expect(screen.getByText(translations.en.rebalance_within_band)).toHaveTextContent('No overweight exposure crossed the sale trigger');
});

test.each(['zh', 'en'])('resolves full rebalance reason keys for each fund in the table and export (%s)', language => {
    localStorage.setItem('appLanguage', language);
    const strategy = strategyTranslations[language];
    const reasons = [
        ['rebalance_triggered_exposure_hold', strategy.rebalance_triggered_exposure_hold],
        ['rebalance_within_band', strategy.advice_reason_hold_within_overweight_band],
        ['rebalance_rounded_sale_search_limit_reached', strategy.rebalance_rounded_sale_search_limit_reached],
        ['rebalance_awaiting_existing_orders', translations[language].rebalance_awaiting_existing_orders],
        ['rebalance_unknown', 'Original explanation', 'Original explanation'],
        [null, 'Original explanation for null', 'Original explanation for null']
    ];
    const recommendationResult = { fund_advice: reasons.map(([reason_code, , reason = 'API text'], index) => ({
        code: String(index), action: 'Hold', reason_code, reason
    })) };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={recommendationResult} /></LanguageProvider>);
    screen.getByTestId('reconciliation-drawer').open = true;
    const html = createPortfolioReportHtml({ language, selectedPoint: { weights: { A: 1 } }, recommendationResult });
    for (const [, label] of reasons) {
        expect(screen.getByRole('cell', { name: label })).toBeVisible();
        expect(html).toContain(label);
    }
});

test.each([
    ['policy_hold', 'within_band', false],
    ['deferred_by_priority', 'awaiting_existing_orders', false],
    ['rebalance_planned', 'rebalance_planned', false],
    ['planner_unexecutable', 'rounded_sale_search_limit_reached', true],
    ['planner_unexecutable', 'no_post_fee_tracking_improvement', true]
])('renders the %s policy decision and its %s reason', (decision, status, warning) => {
    const result = { fund_advice: [], rebalancing: { policy_decision: decision, status } };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} /></LanguageProvider>);
    screen.getByTestId('reconciliation-drawer').open = true;
    const label = screen.getByText(strategyTranslations.zh[`decision_${decision}`]);
    expect(label).toBeVisible();
    expect(label.closest('.recommendation-diagnostic').classList.contains('diagnostic-warning')).toBe(warning);
    if (warning) expect(screen.getByText(strategyTranslations.zh[`rebalance_${status}`])).toBeVisible();
});

test.each([
    ['zh', 9.950199, '¥9.95'],
    ['en', 9.950199, '¥9.95'],
    ['en', 0, '¥0.00'],
    ['en', undefined, '—']
])('displays the API fee total in the %s monthly summary (%s)', (language, transactionFees, expected) => {
    localStorage.setItem('appLanguage', language);
    const result = {
        monthly_budget: 100,
        recommended_monthly_investment: 80,
        transaction_fees: transactionFees,
        fund_advice: [{ code: 'A', name: 'Planned fund', action: 'Buy', amount: 80, buy_fee: 2 }]
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    const feeCard = screen.getByText(language === 'zh' ? '预计交易费用' : 'Estimated fees').closest('.kpi-card');
    expect(feeCard).toHaveTextContent(expected);
});

test('keeps pending proceeds and available cash as separate recommendation rows', () => {
    const result = {
        monthly_budget: 100, recommended_monthly_investment: 0,
        decision_readiness: 'research_only', cash_reserve_shortfall: 400,
        fund_advice: [
            { code: 'Cash', name: 'Available cash', action: 'Hold', amount: 100, executable_holding: 100 },
            { code: 'PendingCash', name: 'Pending proceeds', action: 'Hold', amount: 400, executable_holding: 400 }
        ]
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    expect(screen.getAllByText('Available cash').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Pending proceeds').length).toBeGreaterThan(0);
});

test('retains the monthly plan while showing a risk preference warning', () => {
    const result = {
        monthly_budget: 100, recommended_monthly_investment: 100,
        optimizer_info: { drawdown_preference_exceeded: true },
        fund_advice: [{ code: 'A', name: 'Planned fund', action: 'Buy', amount: 100 }]
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    expect(screen.getByText(/模型估计风险仍超过所设偏好|Estimated risk still exceeds/)).toBeInTheDocument();
    expect(screen.getAllByText('Planned fund').length).toBeGreaterThan(0);
});


test('labels standard-month allocations as staged totals', () => {
    const result = { monthly_budget: 3000, recommended_monthly_investment: 3000, fund_advice: [], execution_allocation: {
        planning_period_days: 30, planned_purchase_days: 21, status: 'ok', unspent_budget: 0
    }};
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    expect(screen.getByText(/规划周期为 30 个自然日，按 21 个可交易日估算/)).toBeInTheDocument();
    expect(screen.getByText(/这是分批投入总额/)).toBeInTheDocument();
});

test('displays account_unspent_budget rather than risky-only allocator remainder after RiskFree buy', () => {
    const result = {
        monthly_budget: 100,
        recommended_monthly_investment: 100,
        fund_advice: [],
        execution_allocation: {
            planning_period_days: 30,
            planned_purchase_days: 21,
            status: 'ok',
            unspent_budget: 50,
            risky_allocator_unspent_budget: 50,
            account_unspent_budget: 0
        }
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    expect(screen.getByText(/ok\s*·.*¥0\.00/)).toBeInTheDocument();
    expect(screen.queryByText(/¥50\.00/)).not.toBeInTheDocument();
});

test('explains when combined substitution-group exposures are already on target', () => {
    const result = {
        monthly_budget: 0,
        recommended_monthly_investment: 0,
        target_reached: false,
        group_target_reached: true,
        cash_reserve_shortfall: 0,
        fund_advice: []
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    expect(screen.getByText(/各替代组总敞口已达标/)).toBeInTheDocument();
});
