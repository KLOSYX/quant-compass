import React from 'react';
import { render, screen } from '@testing-library/react';
import MonthlyRecommendation from './MonthlyRecommendation';
import { LanguageProvider } from './LanguageContext';

afterEach(() => localStorage.removeItem('appLanguage'));

test.each([
    ['zh', 9.950199, '总交易费用: ¥9.95'],
    ['en', 9.950199, 'Total Transaction Fees: ¥9.95'],
    ['en', 0, 'Total Transaction Fees: ¥0.00'],
    ['en', undefined, 'Total Transaction Fees: —']
])('displays the API fee total in the %s monthly summary (%s)', (language, transactionFees, expected) => {
    localStorage.setItem('appLanguage', language);
    const result = {
        monthly_budget: 100,
        recommended_monthly_investment: 80,
        transaction_fees: transactionFees,
        fund_advice: [{ code: 'A', name: 'Planned fund', action: 'Buy', amount: 80, buy_fee: 2 }]
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    expect(screen.getByText(expected)).toBeInTheDocument();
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
    expect(screen.getByText('Available cash')).toBeInTheDocument();
    expect(screen.getByText('Pending proceeds')).toBeInTheDocument();
});

test('retains the monthly plan while showing a risk preference warning', () => {
    const result = {
        monthly_budget: 100, recommended_monthly_investment: 100,
        optimizer_info: { drawdown_preference_exceeded: true },
        fund_advice: [{ code: 'A', name: 'Planned fund', action: 'Buy', amount: 100 }]
    };
    render(<LanguageProvider><MonthlyRecommendation recommendationResult={result} onExport={() => {}} /></LanguageProvider>);
    expect(screen.getByText(/模型估计风险仍超过所设偏好|Estimated risk still exceeds/)).toBeInTheDocument();
    expect(screen.getByText('Planned fund')).toBeInTheDocument();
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
