import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import {
    buildAssetCategoriesPayload,
    buildSubstituteForPayload,
    getRecommendationEvidence,
    getRecommendedFrontierPoint,
    sanitizeLegacyHoldings
} from './PortfolioOptimizer';
import PortfolioOptimizer from './PortfolioOptimizer';
import { LanguageProvider } from './LanguageContext';
import { translations } from './i18n/translations';
import { strategyTranslations } from './i18n/strategyTranslations';
import { ledgerTranslations } from './i18n/ledgerTranslations';

jest.mock('echarts-for-react', () => ({ onEvents, option }) => (
    <button
        type="button"
        data-testid="mock-frontier-chart"
        data-tooltip={option?.series?.[0]?.type === 'scatter' && option.series[0].data.length
            ? option.tooltip.formatter({ data: option.series[0].data[0] }) : ''}
        onClick={() => onEvents?.click?.({ dataIndex: 0 })}
    >
        mock chart
    </button>
));

const locale = (lang = 'zh') => ({ ...translations[lang], ...strategyTranslations[lang], ...ledgerTranslations[lang] });

function enterGoalStep1(t) {
    const startBtn = screen.queryByRole('button', { name: t.home_start_setup_cta })
        || screen.queryByRole('button', { name: t.home_action_goal_cta });
    if (startBtn) fireEvent.click(startBtn);
}

function enterGoalStep2(t) {
    enterGoalStep1(t);
    const step2Btn = screen.queryByRole('button', { name: t.goal_step2_label });
    if (step2Btn && !step2Btn.disabled) fireEvent.click(step2Btn);
}

function openManualDrawer(t) {
    const drawer = screen.getByText(t.goal_manual_toggle).closest('details');
    drawer.open = true;
}

beforeEach(() => {
    localStorage.clear();
    jest.restoreAllMocks();
});

test('keeps a removed target through reload and review until a valid manual replacement is confirmed', async () => {
    const t = locale('zh');
    const original = JSON.stringify({ weights: { A: 0.75, B: 0.25 } });
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A', B: 'Fund B' }));
    localStorage.setItem('confirmedTarget', original);
    const fetchMock = jest.spyOn(global, 'fetch').mockResolvedValue({ ok: true, json: async () => ({
        efficient_frontier: [{ weights: { A: 1 }, risk: 0.1, return: 0.05 }], recommended_point_index: 0
    }) });
    const app = <LanguageProvider><PortfolioOptimizer /></LanguageProvider>;
    const first = render(app);
    enterGoalStep1(t);
    fireEvent.click(screen.getByRole('button', { name: t.workbench_remove_fund.replace('{fund}', 'Fund B') }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_step2_label }));
    expect(screen.getByRole('alert')).toHaveTextContent(t.incompatible_saved_target);
    expect(localStorage.getItem('confirmedTarget')).toBe(original);
    fireEvent.click(screen.getByRole('button', { name: t.review_candidates }));
    fireEvent.click(await screen.findByRole('button', { name: t.target_cancel_preview }));
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).not.toHaveProperty('target_weights');
    expect(localStorage.getItem('confirmedTarget')).toBe(original);
    first.unmount();

    render(app);
    expect(screen.getByRole('alert')).toHaveTextContent('B');
    enterGoalStep2(t);
    openManualDrawer(t);
    const edit = () => fireEvent.click(screen.getByRole('button', { name: t.manual_target_editor }));
    const setWeight = value => fireEvent.change(screen.getByLabelText('Fund A (A) (%)'), { target: { value } });
    edit();
    expect(screen.getByLabelText('Fund A (A) (%)')).toHaveValue(75);
    for (const invalid of ['-1', '', '99', '101']) {
        setWeight(invalid);
        expect(screen.getByRole('button', { name: t.manual_preview })).toBeDisabled();
        expect(screen.getByText(t.manual_invalid, { exact: false })).toBeVisible();
    }
    setWeight('100');
    fireEvent.click(screen.getByRole('button', { name: t.manual_preview }));
    expect(localStorage.getItem('confirmedTarget')).toBe(original);
    fireEvent.click(screen.getByRole('button', { name: t.target_cancel_preview }));
    expect(localStorage.getItem('confirmedTarget')).toBe(original);
    edit();
    setWeight('100');
    fireEvent.click(screen.getByRole('button', { name: t.manual_preview }));
    fireEvent.click(screen.getByRole('button', { name: t.target_confirm_switch }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual({ A: 1 });
    fireEvent.click(screen.getByRole('button', { name: t.goal_confirmed_next_monthly_cta }));
    expect(screen.getByLabelText(t.monthly_budget_label)).toBeVisible();
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(['/api/analyze']);
});

test('preserves legacy holdings for explicit migration rather than silently dropping wealth', () => {
    expect(sanitizeLegacyHoldings({ '000001': '1200', RiskFree: '300' })).toEqual({
        '000001': '1200', RiskFree: '300'
    });
});

test.each([
    ['linked substitute', { '990001': 0.6, '990002': 0.4 }, { '990002': '990001' }, { '990001': 1, '990002': 0 }],
    ['zero synthetic RiskFree', { '990001': 1, RiskFree: 0 }, {}, { '990001': 1 }]
])('repairs a restored target with %s through explicit preview before monthly execution', async (_, saved, substitutes, repaired) => {
    const t = locale('en');
    const codes = Object.keys(repaired);
    localStorage.setItem('appLanguage', 'en');
    localStorage.setItem('fundCodes', JSON.stringify(codes));
    localStorage.setItem('fundNames', JSON.stringify({ '990001': 'Fund A', '990002': 'Fund B' }));
    localStorage.setItem('fundSubstituteFor', JSON.stringify(substitutes));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights: saved }));
    localStorage.setItem('monthlyInvestment', '20');
    const api = jest.spyOn(global, 'fetch').mockResolvedValue({ ok: true, json: async () => ({ fund_advice: [] }) });
    const app = <LanguageProvider><PortfolioOptimizer /></LanguageProvider>;
    const first = render(app);
    expect(screen.getByRole('alert')).toHaveTextContent(substitutes['990002']
        ? t.target_positive_substitute.replace('{code}', '990002').replace('{primary}', '990001') : t.target_inactive_riskfree);
    enterGoalStep2(t);
    openManualDrawer(t);
    fireEvent.click(screen.getByRole('button', { name: t.manual_target_editor }));
    if (substitutes['990002']) {
        const substitute = screen.getByRole('spinbutton', { name: /Fund B/ });
        expect(substitute).toBeDisabled();
        expect(substitute).toHaveValue(0);
        expect(screen.getByRole('button', { name: t.manual_preview })).toBeDisabled();
        fireEvent.change(screen.getByLabelText('Fund A (990001) (%)'), { target: { value: '100' } });
    } else {
        expect(screen.getByText(t.manual_retire_riskfree)).toBeVisible();
    }
    fireEvent.click(screen.getByRole('button', { name: t.manual_preview }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(saved);
    fireEvent.click(screen.getByRole('button', { name: t.target_confirm_switch }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(repaired);
    first.unmount();

    render(app);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await screen.findByRole('region', { name: t.recommend_title });
    expect(api.mock.calls.map(([url]) => url)).toEqual(['/api/current_recommendation']);
    expect(JSON.parse(api.mock.calls[0][1].body)).toMatchObject({ weights: repaired, substitute_for: substitutes });
});

test('retiring a positive synthetic sleeve omits its zero key only after confirmation', () => {
    const t = locale('en');
    const weights = { A: 0.6, RiskFree: 0.4 };
    localStorage.setItem('appLanguage', 'en');
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights }));
    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep2(t);
    openManualDrawer(t);
    fireEvent.click(screen.getByRole('button', { name: t.manual_target_editor }));
    fireEvent.change(screen.getByLabelText('RiskFree (%)'), { target: { value: '0' } });
    fireEvent.change(screen.getByLabelText('A (%)'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: t.manual_preview }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(weights);
    fireEvent.click(screen.getByRole('button', { name: t.target_confirm_switch }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual({ A: 1 });
});

test('reviews the fund universe while keeping a separate RiskFree sleeve in the monthly target', async () => {
    const t = locale('zh');
    const weights = { A: 0.7, RiskFree: 0.3 };
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights }));
    localStorage.setItem('monthlyInvestment', '200');
    const fetchMock = jest.spyOn(global, 'fetch').mockImplementation(async url => ({ ok: true, json: async () =>
        url === '/api/analyze' ? {
            analysis_status: 'target_only_fallback',
            fallback_target: { weights: { A: 1 }, target_source: 'equal_weight_fallback' },
            blocked_fund_codes: ['A']
        } : { monthly_budget: 200, fund_advice: [] }
    }));
    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep2(t);
    fireEvent.click(screen.getByRole('button', { name: t.review_candidates }));
    expect(await screen.findByRole('status')).toHaveTextContent(t.review_fallback_saved);
    fireEvent.click(screen.getByRole('button', { name: t.goal_confirmed_next_monthly_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await screen.findByRole('region', { name: t.recommend_title });
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(['/api/analyze', '/api/current_recommendation']);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).not.toHaveProperty('target_weights');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body).weights).toEqual(weights);
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(weights);
});

test.each(['zh', 'en'])('keeps legacy and removed holdings editable until explicitly corrected (%s)', async language => {
    const t = locale(language);
    localStorage.setItem('appLanguage', language);
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'C']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A', B: 'Removed Fund B', C: 'Fund C' }));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights: { A: 1 } }));
    localStorage.setItem('initialHoldings', JSON.stringify({ A: '1000', RiskFree: '300', B: '200' }));
    localStorage.setItem('currentCash', '20');
    localStorage.setItem('monthlyInvestment', '1000');
    const fetchMock = jest.spyOn(global, 'fetch').mockImplementation(async (url, options) => {
        const body = JSON.parse(options.body);
        if (body.current_holdings.B || body.current_holdings.RiskFree) {
            return { ok: false, json: async () => ({ detail: 'Stored holdings require correction' }) };
        }
        return { ok: true, json: async () => ({ monthly_budget: 1000, recommended_monthly_investment: 1000, fund_advice: [] }) };
    });
    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    expect(screen.getByLabelText('RiskFree')).toHaveValue(300);
    expect(screen.getByLabelText('Removed Fund B')).toHaveValue(200);
    expect(screen.getByText(t.legacy_riskfree_holding_help)).toBeInTheDocument();
    expect(screen.getByText(t.outside_universe_holding_help)).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem('initialHoldings'))).toEqual({ A: '1000', RiskFree: '300', B: '200' });

    fireEvent.change(screen.getByLabelText('Removed Fund B'), { target: { value: '150' } });
    fireEvent.click(screen.getByRole('button', { name: `${t.clear_verified_holding} RiskFree` }));
    expect(JSON.parse(localStorage.getItem('initialHoldings'))).toEqual({ A: '1000', B: '150' });
    expect(localStorage.getItem('currentCash')).toBe('20');
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Stored holdings require correction');
    let requests = fetchMock.mock.calls.filter(([url]) => url === '/api/current_recommendation');
    expect(JSON.parse(requests[0][1].body).current_holdings).toEqual({ A: 1000, B: 150 });

    fireEvent.click(screen.getByRole('button', { name: t.monthly_step2_label }));
    fireEvent.click(screen.getByRole('button', { name: `${t.clear_verified_holding} Removed Fund B` }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url === '/api/current_recommendation')).toHaveLength(2));
    requests = fetchMock.mock.calls.filter(([url]) => url === '/api/current_recommendation');
    const corrected = JSON.parse(requests[1][1].body);
    expect(corrected.current_holdings).toEqual({ A: 1000 });
    expect(corrected.current_cash).toBe(20);
});

test('builds explicit categories only for the current analysis universe', () => {
    expect(buildAssetCategoriesPayload(
        ['000001', '000002', '000003'],
        { '000001': 'equity', '000002': 'bond', retired: 'gold' }
    )).toEqual({
        '000001': 'equity',
        '000002': 'bond',
        '000003': 'other'
    });
});

test('builds only valid substitute relationships in the current fund universe', () => {
    expect(buildSubstituteForPayload(
        ['A', 'B', 'C'],
        { A: '', B: ' A ', C: 'C', old: 'A', ignored: 'missing' }
    )).toEqual({
        B: 'A'
    });
});

test('resolves the backend recommended frontier point for explicit reset', () => {
    const frontier = [{ risk: 0.1 }, { risk: 0.2 }];
    expect(getRecommendedFrontierPoint({
        efficient_frontier: frontier,
        recommended_point_index: 1
    })).toBe(frontier[1]);
    expect(getRecommendedFrontierPoint({
        efficient_frontier: frontier,
        recommended_point_index: null
    })).toBeNull();
    expect(translations.zh.reset_to_recommended_point).toContain('参考点');
    expect(translations.en.reset_to_recommended_point).toContain('Minimum-Risk Reference');
});

test('exposes the evidence attached to the backend recommendation', () => {
    const frontier = [{ risk: 0.1 }, { risk: 0.2, frontier_walk_forward_sharpe: 0.8 }];
    expect(getRecommendationEvidence({
        efficient_frontier: frontier,
        recommended_point_index: 1,
        recommended_point_selection: {
            eligible_count: 3,
            total_count: 20,
            confidence: 'limited'
        }
    })).toEqual({
        point: frontier[1],
        eligibleCount: 3,
        totalCount: 20,
        confidence: 'limited'
    });
});

test('shows an explicit reset button and evidence inside Pro View after analysis', async () => {
    const t = locale('zh');
    localStorage.setItem('plannedPurchaseDays', '1');
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A' }));
    jest.spyOn(global, 'fetch').mockResolvedValue({
        ok: true,
        json: async () => ({
            efficient_frontier: [
                { risk: 0.1, return: 0.05, weights: { A: 1 } },
                {
                    risk: 0.2, return: 0.08, weights: { A: 1 },
                    frontier_walk_forward_start_date: '2025-10-31',
                    frontier_walk_forward_end_date: '2025-12-31',
                    frontier_walk_forward_observations: 3,
                    frontier_walk_forward_sharpe: 0.75,
                    frontier_walk_forward_annualized_return: 0.07,
                    frontier_walk_forward_max_drawdown: 0.12,
                    frontier_walk_forward_weight_stability: 0.82
                }
            ],
            recommended_point_index: 1,
            recommended_point_selection: { eligible_count: 4, total_count: 20, confidence: 'limited' },
            fund_names: { A: 'Fund A' },
            asset_categories: { A: 'equity' },
            backtest_period: { start_date: '2023-01-01', end_date: '2026-01-01' },
            warnings: []
        })
    });

    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep1(t);
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));

    const confirmButton = await screen.findByRole('button', { name: t.target_confirm_switch });
    expect(localStorage.getItem('confirmedTarget')).toBeNull();
    fireEvent.click(confirmButton);

    const proView = screen.getByTestId('goal-pro-view');
    proView.open = true;
    const resetButton = screen.getByRole('button', { name: t.reset_to_recommended_point });
    const diagnostic = screen.getByTestId('dynamic-frontier-diagnostic');
    expect(diagnostic).not.toHaveAttribute('open');
    expect(diagnostic).toHaveTextContent('2025-10-31 至 2025-12-31');
    expect(diagnostic).toHaveTextContent('有效观测 3 个月');
    expect(diagnostic).toHaveTextContent('不是当前选中点或已确认固定目标的样本外成绩');
    const tooltip = screen.getByTestId('mock-frontier-chart').getAttribute('data-tooltip');
    expect(tooltip).toContain(t.frontier_fixed_statistics);
    expect(tooltip).not.toContain(t.walk_forward_return);
    expect(tooltip).not.toContain('Sharpe');
    const analysisRequest = global.fetch.mock.calls.find(([url]) => url === '/api/analyze');
    expect(JSON.parse(analysisRequest[1].body).planned_purchase_days).toBe(21);
    expect(JSON.parse(analysisRequest[1].body).planning_period_days).toBe(30);
    expect(resetButton).toBeDisabled();
    expect(screen.getByTestId('recommendation-evidence')).toHaveTextContent('4/20');
    expect(screen.getByTestId('recommendation-evidence')).toHaveTextContent('0.75');
    expect(screen.getByTestId('recommendation-evidence')).toHaveTextContent(t.recommendation_limited_confidence);

    fireEvent.click(screen.getByTestId('mock-frontier-chart'));
    expect(resetButton).toBeDisabled();
    expect(screen.queryByRole('button', { name: t.target_confirm_switch })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: t.goal_confirmed_next_monthly_cta }));
    fireEvent.click(screen.getByRole('button', { name: new RegExp(t.monthly_exceptions_toggle.slice(0, 6)) }));
    fireEvent.change(screen.getByLabelText(t.planning_period_days), { target: { value: '45' } });
    fireEvent.change(screen.getByLabelText(t.planned_purchase_days), { target: { value: '32' } });
    expect(localStorage.getItem('planningPeriodDays')).toBe('45');
    expect(localStorage.getItem('estimatedTradingDays')).toBe('32');
});

test('keeps analysis warnings in a compact expandable methodology section inside Pro View', async () => {
    const t = locale('zh');
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A' }));
    jest.spyOn(global, 'fetch').mockResolvedValue({
        ok: true,
        json: async () => ({
            efficient_frontier: [{ risk: 0.1, return: 0.05, weights: { A: 1 } }],
            recommended_point_index: 0,
            recommended_point_selection: { eligible_count: 1, total_count: 1, confidence: 'standard' },
            fund_names: { A: 'Fund A' },
            asset_categories: { A: 'equity' },
            backtest_period: { start_date: '2023-01-01', end_date: '2026-01-01' },
            warnings: ['First methodology note', 'Second methodology note']
        })
    });

    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep1(t);
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    const proView = await screen.findByTestId('goal-pro-view');
    proView.open = true;

    const summary = screen.getByText(t.methodology_notes_title);
    const details = summary.closest('details');
    expect(details).not.toHaveAttribute('open');
    expect(details).toHaveTextContent('2 条说明');
    expect(details).toHaveTextContent('First methodology note');
    expect(details).toHaveTextContent('Second methodology note');
});

test('distinguishes fund portfolio ratio from equity exposure in copy', () => {
    expect(translations.zh.suggested_target).toContain('基金');
    expect(translations.en.suggested_target).toContain('Fund');
    expect(translations.zh.target_equity_exposure).toContain('股票权益');
    expect(translations.en.target_equity_exposure).toContain('Equity Exposure');
});

test('explains the executable walk-forward comparison separately from the frontier', () => {
    expect(translations.zh.executable_walk_forward_title).toContain('可执行策略');
    expect(translations.zh.executable_walk_forward_note).toContain('只使用当时可见数据');
    expect(translations.zh.wf_low_evidence).toContain('不足以支持策略切换');
    expect(translations.en.wf_full_strategy).not.toContain('Kelly');
});

test('states that covariance ablation does not auto-switch the production model', () => {
    expect(translations.zh.covariance_ablation_note).toContain('不会自动切换');
    expect(translations.en.covariance_ablation_note).toContain('never switched automatically');
});

test('shows a cached fund name before portfolio analysis', async () => {
    const t = locale('zh');
    localStorage.setItem('fundCodes', JSON.stringify(['016149']));
    localStorage.setItem('fundNames', JSON.stringify({ '016149': '招商安泰债券A' }));

    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep1(t);

    expect(await screen.findByText('招商安泰债券A')).toBeInTheDocument();
    expect(screen.getByText('016149')).toBeInTheDocument();
});

test('resolves and persists missing fund names before analysis', async () => {
    const t = locale('zh');
    localStorage.setItem('fundCodes', JSON.stringify(['270023']));
    jest.spyOn(global, 'fetch').mockResolvedValue({
        ok: true,
        json: async () => ({ fund_names: { '270023': '广发全球精选股票' } })
    });

    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep1(t);

    expect(await screen.findByText('广发全球精选股票')).toBeInTheDocument();
    await waitFor(() => {
        expect(JSON.parse(localStorage.getItem('fundNames'))).toEqual({
            '270023': '广发全球精选股票'
        });
    });
    expect(global.fetch).toHaveBeenCalledWith('/api/fund_names', expect.objectContaining({ method: 'POST' }));
});

test('labels fixed-target backtests without retired strategy terminology', () => {
    const keys = [
        'title_suffix_actual', 'chart_strategy_suffix', 'chart_tooltip_strategy',
        'tooltip_strategy_title', 'strat_ideal_fixed_target', 'strat_actual_fixed_target',
        'backtest_note_fixed_target_theory', 'backtest_note_fixed_target_actual',
        'fixed_target_theory', 'fixed_target_actual'
    ];
    ['zh', 'en'].forEach(language => {
        keys.forEach(key => {
            expect(translations[language][key]).not.toContain('Kelly');
            expect(translations[language][key]).toBeTruthy();
            expect(translations[language][key]).not.toMatch(/\bVA\b/);
        });
    });
});

test('partial return data exposes a monthly plan without requesting blocked backtests', async () => {
    const t = locale('zh');
    localStorage.setItem('fundCodes', JSON.stringify(['006662']));
    localStorage.setItem('fundNames', JSON.stringify({ '006662': 'Fund A' }));
    localStorage.setItem('monthlyInvestment', '1000');
    const fetchMock = jest.spyOn(global, 'fetch').mockImplementation(async url => ({
        ok: true,
        json: async () => url === '/api/analyze' ? {
            analysis_status: 'target_only_fallback', fallback_message: '总收益未核验，使用备用配置',
            fallback_target: { weights: { '006662': 1 }, risk: null, return: null },
            efficient_frontier: [], recommended_point_index: null,
            fund_names: { '006662': 'Fund A' }, warnings: [],
            backtest_period: { start_date: '2026-01-01', end_date: '2026-08-31' }
        } : { monthly_budget: 1000, fund_advice: [], fallback_used: true }
    }));
    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep1(t);
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    expect(await screen.findByRole('status')).toHaveTextContent('总收益未核验');
    expect(screen.queryByTestId('mock-frontier-chart')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: t.nav_back_home }));
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url === '/api/current_recommendation')).toBe(true));
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/backtest_strategies')).toBe(false);
});

test('keeps a confirmed target across reanalysis and reload and sends pending execution inputs', async () => {
    const t = locale('zh');
    const target = { weights: { A: 0.7, B: 0.3 }, risk: 0.1, return: 0.05 };
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A', B: 'Fund B' }));
    localStorage.setItem('confirmedTarget', JSON.stringify(target));
    localStorage.setItem('monthlyInvestment', '1000');
    localStorage.setItem('pendingProceeds', '500');
    localStorage.setItem('pendingSells', JSON.stringify({ A: '200' }));
    const fetchMock = jest.spyOn(global, 'fetch').mockImplementation(async url => ({
        ok: true,
        json: async () => url === '/api/analyze' ? {
            analysis_status: 'target_only_fallback', fallback_message: 'Target only',
            fallback_target: { weights: { A: 0.5, B: 0.5 }, risk: null, return: null },
            efficient_frontier: [], recommended_point_index: null,
            fund_names: { A: 'Fund A', B: 'Fund B' }, warnings: [],
            backtest_period: { start_date: '2026-01-01', end_date: '2026-08-31' }
        } : { monthly_budget: 1000, recommended_monthly_investment: 1000, fund_advice: [] }
    }));
    const first = render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    for (let i = 0; i < 2; i++) {
        enterGoalStep1(t);
        fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
        fireEvent.click(await screen.findByTestId('confirm-history'));
        await screen.findByRole('status');
        fireEvent.click(screen.getByRole('button', { name: t.goal_confirmed_next_monthly_cta }));
        fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
        fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
        await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url === '/api/current_recommendation')).toHaveLength(i + 1));
        fireEvent.click(screen.getByRole('button', { name: t.nav_back_home }));
    }
    first.unmount();

    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep1(t);
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    await screen.findByRole('status');
    const analysisRequests = fetchMock.mock.calls.filter(([url]) => url === '/api/analyze');
    expect(analysisRequests).toHaveLength(3);
    analysisRequests.forEach(([, options]) => expect(JSON.parse(options.body).target_weights).toEqual(target.weights));
    fetchMock.mock.calls.filter(([url]) => url === '/api/current_recommendation').forEach(([, options]) => {
        const body = JSON.parse(options.body);
        expect(body.weights).toEqual(target.weights);
        expect(body).not.toHaveProperty('authorizeNext');
        expect(body).not.toHaveProperty('authorize_settled_next_period');
        expect(body.pending_reserve_proceeds).toBe(500);
        expect(body.pending_investment_proceeds).toBe(0);
        expect(body).not.toHaveProperty('pending_sale_proceeds');
        expect(body.pending_sell_amounts).toEqual({ A: 200 });
        expect(body.strategy_mode).toBe('fixed_weight');
    });
});

test('advanced settings show cash reserve up front and add fund exceptions only when needed', async () => {
    const t = locale('zh');
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B', 'C']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A', B: 'Fund B', C: 'Fund C' }));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights: { A: 0.5, B: 0.3, C: 0.2 } }));
    localStorage.setItem('redemptionLimits', JSON.stringify({ A: '0' }));
    const { container } = render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    expect(screen.getByLabelText(t.monthly_reserve_label)).toBeVisible();

    const toggle = screen.getByRole('button', { name: new RegExp(t.monthly_exceptions_toggle.slice(0, 6)) });
    fireEvent.click(toggle);
    expect(screen.getByLabelText(t.available_cash)).toBeVisible();
    const details = screen.getByText(t.settings_transactions).closest('details');
    expect(details).not.toHaveAttribute('open');
    expect(details).toHaveTextContent(t.settings_has_values);
    expect(container.querySelector('#redeem-A')).toHaveValue(0);
    expect(container.querySelector('#pending-B')).toBeNull();
    expect(container.querySelector('#pending-C')).toBeNull();
    fireEvent.click(details.querySelector('summary'));
    fireEvent.change(screen.getByLabelText(t.settings_add_fund), { target: { value: 'B' } });
    fireEvent.change(container.querySelector('#pending-B'), { target: { value: '200' } });
    fireEvent.change(container.querySelector('#redeem-B'), { target: { value: '0' } });
    fireEvent.click(toggle);
    fireEvent.click(toggle);
    expect(container.querySelector('#pending-B')).toHaveValue(200);
    expect(container.querySelector('#redeem-B')).toHaveValue(0);
    const reopened = screen.getByText(t.settings_transactions).closest('details');
    fireEvent.click(reopened.querySelector('summary'));
    fireEvent.click(screen.getByRole('button', { name: `${t.settings_remove} Fund B` }));
    expect(container.querySelector('#pending-B')).toBeNull();
    expect(JSON.parse(localStorage.getItem('pendingSells')).B).toBe('');
    expect(JSON.parse(localStorage.getItem('redemptionLimits')).A).toBe('0');
});

test.each(['zh', 'en'])('target preview requires confirmation and supports persisted undo (%s)', async language => {
    const t = locale(language);
    const original = { weights: { A: 0.8, B: 0.2 }, risk: 0.1, return: 0.05 };
    const candidate = { weights: { A: 0.1, B: 0.9 }, risk: 0.11, return: 0.055 };
    localStorage.setItem('appLanguage', language);
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A', B: 'Fund B' }));
    localStorage.setItem('confirmedTarget', JSON.stringify(original));
    const fetchMock = jest.spyOn(global, 'fetch').mockResolvedValue({ ok: true, json: async () => ({
        efficient_frontier: [candidate], recommended_point_index: 0,
        fund_names: { A: 'Fund A', B: 'Fund B' }, warnings: [],
        backtest_period: { start_date: '2023-01-01', end_date: '2026-01-01' }
    }) });
    let view = render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    const analyzeFromHome = async () => {
        enterGoalStep1(t);
        fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
        fireEvent.click(await screen.findByTestId('confirm-history'));
        const proView = await screen.findByTestId('goal-pro-view');
        proView.open = true;
    };
    await analyzeFromHome();
    fireEvent.click(screen.getByTestId('mock-frontier-chart'));
    expect(screen.getByText(t.target_preview_title)).toBeInTheDocument();
    expect(screen.getByText(t.target_max_change.replace('{value}', '70.00'))).toBeInTheDocument();
    expect(screen.getByText('-70.00')).toBeInTheDocument();
    expect(screen.getByText('+70.00')).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(original.weights);
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/current_recommendation')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: t.target_cancel_preview }));
    expect(screen.queryByText(t.target_preview_title)).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('mock-frontier-chart'));
    fireEvent.click(screen.getByRole('button', { name: t.goal_step1_label }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    const refreshedPro = await screen.findByTestId('goal-pro-view');
    refreshedPro.open = true;
    expect(screen.queryByText(t.target_preview_title)).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(original.weights);
    fireEvent.click(screen.getByRole('button', { name: t.reset_to_recommended_point }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(original.weights);
    fireEvent.click(screen.getByRole('button', { name: t.target_confirm_switch }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(candidate.weights);
    expect(JSON.parse(localStorage.getItem('previousConfirmedTarget')).weights).toEqual(original.weights);
    expect(screen.getByRole('status')).toHaveTextContent(t.target_switch_done);
    view.unmount();

    view = render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    await analyzeFromHome();
    expect(JSON.parse(fetchMock.mock.calls.filter(([url]) => url === '/api/analyze').at(-1)[1].body).target_weights).toEqual(candidate.weights);
    fireEvent.click(screen.getByRole('button', { name: t.target_undo }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(candidate.weights);
    fireEvent.click(screen.getByRole('button', { name: t.target_confirm_switch }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(original.weights);
    expect(localStorage.getItem('previousConfirmedTarget')).toBeNull();
    expect(screen.queryByRole('button', { name: t.target_undo })).not.toBeInTheDocument();
});

test('does not silently auto-open a frontier preview when target_candidates.default_candidate_id is null', async () => {
    const t = locale('zh');
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A', B: 'Fund B' }));
    localStorage.setItem('fundAssetCategories', JSON.stringify({ A: 'equity', B: 'bond' }));
    jest.spyOn(global, 'fetch').mockResolvedValue({
        ok: true,
        json: async () => ({
            efficient_frontier: [{ weights: { A: 0.1, B: 0.9 }, risk: 0.05, return: 0.04 }],
            recommended_point_index: 0,
            target_candidates: {
                default_candidate_id: null,
                primary_candidate_ids: ['path_balanced'],
                candidates: {
                    path_balanced: { id: 'path_balanced', s: 1.5, growth_share: 0.5, weights: { A: 0.5, B: 0.5 }, cagr: 0.06, max_drawdown: 0.08 }
                }
            }
        })
    });
    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    enterGoalStep1(t);
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    const card = await screen.findByTestId('goal-card-path_balanced');
    expect(screen.queryByRole('heading', { name: t.target_preview_title })).not.toBeInTheDocument();
    expect(localStorage.getItem('confirmedTarget')).toBeNull();
    fireEvent.click(card.querySelector('button'));
    expect(screen.getByRole('heading', { name: t.target_preview_title })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: t.target_confirm_switch }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual({ A: 0.5, B: 0.5 });
});
