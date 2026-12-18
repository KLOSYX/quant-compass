import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import MonthlyRecommendation from './MonthlyRecommendation';
import { LanguageProvider } from './LanguageContext';
import { translations } from './i18n/translations';
import { strategyTranslations } from './i18n/strategyTranslations';
import { ledgerTranslations } from './i18n/ledgerTranslations';
import * as reports from './exportPortfolioReport';

jest.mock('echarts-for-react', () => () => <div />);

const t = { ...translations.zh, ...ledgerTranslations.zh };
const strategy = strategyTranslations.zh;
const renderInChinese = component => render(<LanguageProvider>{component}</LanguageProvider>);
const response = body => ({ ok: true, json: async () => body });

beforeEach(() => localStorage.clear());
afterEach(() => jest.restoreAllMocks());

test('binds, restores and clears history proxies with research-only requests', async () => {
    const target = { weights: { OLD: 1, NEW: 0 } };
    const spec = { proxy_code: '159687.SZ', source: 'etf_nav' };
    localStorage.setItem('fundCodes', JSON.stringify(['OLD', 'NEW']));
    localStorage.setItem('fundNames', JSON.stringify({ OLD: 'Original Fund', NEW: 'New Fund' }));
    localStorage.setItem('confirmedTarget', JSON.stringify(target));
    localStorage.setItem('monthlyInvestment', '120');
    const requests = [];
    jest.spyOn(global, 'fetch').mockImplementation(async (url, options) => {
        const body = JSON.parse(options.body);
        requests.push({ url, body });
        if (url === '/api/current_recommendation') return response(plan(0));
        const proxy = body.history_proxies.NEW;
        const history = {
            requested_start_date: '2021-12-02', requested_end_date: '2026-12-02', actual_start_date: '2024-05-31',
            common_months: 32, needs_attention: true, short_sample_level: 'warning',
            limiting_funds: body.substitute_for.NEW ? [] : [{ code: 'NEW', name: 'New Fund', earliest_daily_date: '2024-05-21',
                recovered_start_date_if_resolved: '2022-12-31',
                active_proxy: proxy ? { fund_code: 'NEW', status: 'applied' } : null,
                suggested_proxies: [{ ...spec, name: 'Global ETF', estimated_extension_months: 16 }] }],
            proxy_splices: proxy ? [{ ...proxy, fund_code: 'NEW', status: 'applied', selected_source: proxy.source,
                requested_source: proxy.source, proxy_name: 'Global ETF' }] : []
        };
        if (url === '/api/check_history') return response({ fund_names: { OLD: 'Original Fund', NEW: 'New Fund' }, history_window: history });
        if (url === '/api/backtest_strategies') return response({ fixed_target: {}, history_window: history });
        return response({ efficient_frontier: [], history_window: history,
            backtest_period: { start_date: history.actual_start_date, end_date: history.requested_end_date } });
    });
    const byEndpoint = url => requests.filter(req => req.url === '/api/' + url).map(req => req.body);
    const first = renderInChinese(<App />);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_goal_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    // Pre-check surfaces the batch decision card BEFORE running heavy /api/analyze
    const applyBtn = await screen.findByRole('button', { name: /应用已选代理（1 只）并重新核对/ });
    expect(byEndpoint('analyze')).toHaveLength(0);
    fireEvent.click(applyBtn);
    expect(await screen.findByText(t.review_used)).toBeVisible();
    expect(byEndpoint('analyze')).toHaveLength(0);
    fireEvent.click(await screen.findByTestId('confirm-history'));
    await waitFor(() => expect(byEndpoint('analyze')).toHaveLength(1));
    expect(JSON.parse(localStorage.getItem('fundHistoryProxies'))).toEqual({ NEW: spec });
    expect(byEndpoint('analyze').at(-1).history_proxies).toEqual({ NEW: spec });
    expect(byEndpoint('current_recommendation')).toHaveLength(0);
    expect(byEndpoint('backtest_strategies')).toHaveLength(0);

    first.unmount();
    renderInChinese(<App />);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_goal_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    const proView = await screen.findByTestId('goal-pro-view');
    proView.open = true;
    expect(screen.getByRole('region', { name: strategy.history_title })).toBeVisible();
    expect(byEndpoint('analyze').at(-1).history_proxies).toEqual({ NEW: spec });

    fireEvent.click(screen.getByRole('button', { name: t.nav_back_home }));
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await screen.findByRole('region', { name: t.recommend_title });
    expect(byEndpoint('current_recommendation')).toHaveLength(1);
    expect(byEndpoint('current_recommendation')[0]).not.toHaveProperty('history_proxies');
    expect(byEndpoint('backtest_strategies')).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: t.nav_research_hub }));
    fireEvent.click(screen.getByRole('button', { name: t.research_run_backtest_cta }));
    await screen.findByRole('heading', { name: t.backtest_compare });
    expect(screen.getAllByRole('region', { name: strategy.history_title })).toHaveLength(1);
    expect(byEndpoint('backtest_strategies')).toHaveLength(2);
    for (const request of byEndpoint('backtest_strategies')) {
        expect(request).toMatchObject({ history_proxies: { NEW: spec }, start_date: '2021-12-02' });
    }
    const history = within(screen.getByRole('heading', { name: t.backtest_compare }).closest('section'));
    fireEvent.change(history.getByLabelText(strategy.history_primary), { target: { value: 'OLD' } });
    fireEvent.click(history.getByRole('button', { name: strategy.history_link }));
    await waitFor(() => expect(byEndpoint('analyze').at(-1)).toMatchObject({ history_proxies: {}, substitute_for: { NEW: 'OLD' } }));
    expect(byEndpoint('current_recommendation')).toHaveLength(1);
    expect(JSON.parse(localStorage.getItem('fundHistoryProxies'))).toEqual({});
    expect(JSON.parse(localStorage.getItem('confirmedTarget'))).toEqual(target);
});

test('opens the saved budget and sends only the monthly request, restoring both execution settings on reload', async () => {
    const weights = { A: 0.7, RiskFree: 0.3 };
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights }));
    localStorage.setItem('monthlyInvestment', '240');
    localStorage.setItem('initialHoldings', JSON.stringify({ A: '600', RiskFree: '300' }));
    localStorage.setItem('currentCash', '37');
    const fetchMock = jest.spyOn(global, 'fetch').mockResolvedValue(response({ ...plan(37), fund_names: { A: 'Fund A' } }));
    const first = renderInChinese(<App />);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    expect(screen.getByRole('radio', { name: new RegExp(t.monthly_sell_policy_rebalance_title) })).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    expect(screen.getByLabelText('RiskFree')).toHaveValue(300);
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await screen.findByRole('region', { name: t.recommend_title });
    fireEvent.click(screen.getByRole('button', { name: t.monthly_step2_label }));
    expect(screen.getByLabelText('Fund A')).toHaveValue(600);

    fireEvent.click(screen.getByRole('button', { name: t.monthly_step1_label }));
    fireEvent.click(screen.getByRole('radio', { name: new RegExp(t.monthly_sell_policy_contrib_title) }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_step3_label }));
    expect(screen.getByText(t.monthly_stale_banner)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: t.monthly_step1_label }));
    fireEvent.click(screen.getByRole('button', { name: new RegExp(t.monthly_exceptions_toggle.slice(0, 6)) }));
    fireEvent.click(screen.getByText(t.settings_model).closest('summary'));
    fireEvent.change(screen.getByLabelText(strategy.rebalance_trim_mode), { target: { value: 'to_target' } });
    first.unmount();

    renderInChinese(<App />);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    expect(screen.getByRole('radio', { name: new RegExp(t.monthly_sell_policy_contrib_title) })).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: new RegExp(t.monthly_exceptions_toggle.slice(0, 6)) }));
    fireEvent.click(screen.getByText(t.settings_model).closest('summary'));
    expect(screen.getByLabelText(strategy.rebalance_trim_mode)).toHaveValue('to_target');
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await screen.findByRole('region', { name: t.recommend_title });
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(['/api/current_recommendation', '/api/current_recommendation']);
    [true, false].forEach((enabled, index) => {
        expect(JSON.parse(fetchMock.mock.calls[index][1].body)).toMatchObject({
            weights, current_holdings: { A: 600, RiskFree: 300 }, current_cash: 37, monthly_budget: 240,
            rebalance_enabled: enabled, rebalance_trim_mode: enabled ? 'to_band' : 'to_target'
        });
    });
});

test('guides the first fund entry and highlights the matching date preset', async () => {
    jest.spyOn(global, 'fetch').mockResolvedValue(response({ fund_names: { A: 'Fund A' } }));
    renderInChinese(<App />);
    fireEvent.click(screen.getByRole('button', { name: t.home_start_setup_cta }));
    expect(screen.getByText(t.workbench_empty_assets)).toBeVisible();
    expect(screen.getByRole('button', { name: t.goal_next_analyze_cta })).toBeDisabled();

    fireEvent.change(screen.getByLabelText(t.add_fund_label), { target: { value: ' A ' } });
    fireEvent.click(screen.getByRole('button', { name: t.add_btn, exact: true }));
    expect(await screen.findByText('Fund A')).toBeVisible();
    expect(screen.queryByText(t.workbench_empty_assets)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: t.goal_next_analyze_cta })).toBeEnabled();

    const dateDetails = screen.getByText(t.goal_date_range_toggle).closest('details');
    dateDetails.open = true;
    const oneYear = screen.getByRole('button', { name: t.last_1_year });
    fireEvent.click(oneYear);
    expect(oneYear).toHaveAttribute('aria-pressed', 'true');
    fireEvent.change(screen.getByLabelText(t.start_date), { target: { value: '2022-01-01' } });
    expect(oneYear).toHaveAttribute('aria-pressed', 'false');
});

test('decouples monthly checklist from backtests and runs backtests on demand in ResearchHub', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A' }));
    const analysis = {
        efficient_frontier: [{ risk: 0.1, return: 0.05, weights: { A: 1 } }],
        recommended_point_index: 0,
        target_candidates: {
            default_candidate_id: null,
            primary_candidate_ids: ['path_single_asset'],
            candidates: {
                path_single_asset: { id: 'path_single_asset', s: 2, growth_share: 1, weights: { A: 1 }, cagr: 0.05, max_drawdown: 0.12 }
            }
        },
        fund_names: { A: 'Fund A' },
        backtest_period: { start_date: '2023-01-01', end_date: '2025-12-31' },
        asset_diagnostics: [{ code: 'A', name: 'Fund A', status: 'unused_in_sample' }]
    };
    const backtest = { annualized_return: 0.05, max_drawdown: 0.12 };
    const fetchMock = jest.spyOn(global, 'fetch').mockImplementation(async url => {
        if (url === '/api/analyze') return response(analysis);
        if (url === '/api/current_recommendation') {
            return response({ monthly_budget: 120, recommended_monthly_investment: 80, fund_advice: [] });
        }
        return response({ lump_sum: backtest, dca: backtest, fixed_target: backtest });
    });
    renderInChinese(<App />);
    fireEvent.click(screen.getByRole('button', { name: t.home_start_setup_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    const card = await screen.findByTestId('goal-card-path_single_asset');
    expect(screen.queryByRole('button', { name: t.target_confirm_switch })).not.toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: t.goal_candidate_select_cta }));
    const confirm = await screen.findByRole('button', { name: t.target_confirm_switch });
    fireEvent.click(confirm);
    expect(screen.getByText(t.goal_current_locked_title)).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: t.goal_confirmed_next_monthly_cta }));
    fireEvent.change(screen.getByLabelText(t.monthly_budget_label), { target: { value: '120' } });
    fireEvent.click(screen.getByRole('radio', { name: new RegExp(t.monthly_sell_policy_contrib_title) }));
    fireEvent.click(screen.getByRole('button', { name: new RegExp(t.monthly_exceptions_toggle.slice(0, 6)) }));
    fireEvent.click(screen.getByText(t.settings_model).closest('summary'));
    fireEvent.change(screen.getByLabelText(strategy.rebalance_trim_mode), { target: { value: 'to_target' } });
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    await screen.findByRole('region', { name: t.recommend_title });
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/backtest_strategies')).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: t.nav_research_hub }));
    expect(screen.getByText(t.asset_diagnostics_title)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: t.research_run_backtest_cta }));
    await screen.findByRole('heading', { name: t.backtest_compare });
    const requests = fetchMock.mock.calls.filter(([url]) => url !== '/api/analyze' && url !== '/api/check_history');
    expect(requests.filter(([url]) => url === '/api/backtest_strategies')).toHaveLength(2);
    requests.forEach(([, options]) => expect(JSON.parse(options.body)).toMatchObject({
        rebalance_enabled: false, rebalance_trim_mode: 'to_target'
    }));
});

test('uses server exposures and executable weights and keeps risk sample details collapsed', () => {
    renderInChinese(<MonthlyRecommendation recommendationResult={{
        recommended_monthly_investment: 50,
        cash_reserve_shortfall: 40,
        projected_cash: 35,
        projected_total_wealth: 100,
        current_category_exposures: { equity: 0.242 },
        target_category_exposures: { equity: 0.666 },
        projected_category_exposures: { equity: 0.824 },
        target_deviations: { A: -12.3 },
        optimizer_info: {
            cvar_confidence_status: 'adequate', cvar_data_source: 'daily_rolling_horizon',
            cvar_return_observations: 123, drawdown_preference_exceeded: true
        },
        fund_advice: [
            { code: 'A', name: 'Fund A', action: 'Buy', amount: 50, current_holding: 10, executable_holding: 60, executable_weight: 0.171, reason: 'API reason' },
            { code: 'Cash', name: 'Cash', amount: 10, executable_holding: 20, executable_weight: 0 },
            { code: 'PendingCash', name: 'Pending proceeds', amount: 10, executable_holding: 10 }
        ]
    }} />);

    const catDrawer = screen.getByText(t.monthly_drawer_category_toggle).closest('details');
    expect(catDrawer).not.toHaveAttribute('open');
    catDrawer.open = true;
    const equity = within(catDrawer).getByRole('row', { name: /股票权益/ });
    expect(within(equity).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['24.20%', '82.40%', '66.60%']);
    expect(parseFloat(within(equity).getByText('82.40%').nextElementSibling.firstChild.style.width)).toBe(82.4);

    const reconDrawer = screen.getByTestId('reconciliation-drawer');
    expect(reconDrawer).not.toHaveAttribute('open');
    reconDrawer.open = true;
    const trades = within(screen.getByRole('region', { name: t.workbench_trade_table }));
    expect(trades.getByRole('columnheader', { name: t.workbench_executable_weight })).toBeVisible();
    const cells = row => within(trades.getByRole('row', { name: row })).getAllByRole('cell').map(cell => cell.textContent);
    expect(cells(/^Fund A/)).toEqual(['Fund A', t.action_buy, '¥10.00', '¥50.00', '¥-12.30', '¥60.00', '—', '17.10%', 'API reason']);
    expect(cells(/^Cash/).slice(5, 8)).toEqual(['¥35.00', '—', '0.00%']);
    expect(cells(/^Pending proceeds/)[7]).toBe('—');
    expect(screen.getByText(/现金储备缺口: ¥40.00/)).toBeVisible();
    expect(screen.getByText(t.risk_preference_exceeded_warning)).toBeVisible();

    const summary = screen.getByText(t.monthly_drawer_risk_toggle);
    const details = summary.closest('details');
    expect(details).not.toHaveAttribute('open');
    details.open = true;
    expect(within(details).getByText(/123/)).toBeVisible();
});

test('exports a single submitted account snapshot and invalidates it after an edit', async () => {
    const { download } = await setupAccount();
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    fireEvent.click(await screen.findByRole('button', { name: t.export_report }));
    expect(download).toHaveBeenLastCalledWith(expect.objectContaining({
        currentCash: 370,
        initialHoldings: { A: 6000 },
        recommendationResult: expect.objectContaining({ projected_cash: 370.01 })
    }));

    fireEvent.click(screen.getByRole('button', { name: t.monthly_step1_label }));
    fireEvent.change(screen.getByLabelText(t.monthly_cash_label), { target: { value: '371' } });
    fireEvent.click(screen.getByRole('button', { name: t.monthly_step3_label }));
    expect(screen.getByText(t.monthly_stale_banner)).toBeVisible();
    expect(screen.queryByRole('button', { name: t.export_report })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: t.recommend_title })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: t.monthly_stale_cta }));
    fireEvent.click(await screen.findByRole('button', { name: t.export_report }));
    expect(screen.queryByText(t.monthly_stale_banner)).not.toBeInTheDocument();
    expect(download).toHaveBeenLastCalledWith(expect.objectContaining({
        currentCash: 371,
        recommendationResult: expect.objectContaining({ projected_cash: 371.01 })
    }));
});

test('keeps a response stale when the account changes before it arrives', async () => {
    let complete;
    const waitForResponse = new Promise(resolve => { complete = resolve; });
    await setupAccount(() => waitForResponse);
    fireEvent.click(screen.getByRole('button', { name: t.monthly_generate_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_step1_label }));
    fireEvent.change(screen.getByLabelText(t.monthly_cash_label), { target: { value: '371' } });
    await act(async () => complete(response(plan(370.01))));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_step3_label }));
    expect(screen.getByText(t.monthly_stale_banner)).toBeVisible();
    expect(screen.queryByRole('button', { name: t.export_report })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: t.monthly_stale_cta })).toBeEnabled();
});

const plan = projectedCash => ({
    monthly_budget: 240, recommended_monthly_investment: 200, projected_cash: projectedCash, fund_advice: []
});

async function setupAccount(recommend = inputs => response(plan(inputs.current_cash === 370 ? 370.01 : 371.01))) {
    const target = { weights: { A: 1 } };
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A' }));
    localStorage.setItem('confirmedTarget', JSON.stringify(target));
    localStorage.setItem('currentCash', '370');
    localStorage.setItem('monthlyInvestment', '240');
    localStorage.setItem('initialHoldings', JSON.stringify({ A: '6000' }));
    jest.spyOn(global, 'fetch').mockImplementation(async (url, options) => (
        url === '/api/analyze'
            ? response({ analysis_status: 'target_only_fallback', fallback_target: target })
            : recommend(JSON.parse(options.body))
    ));
    const download = jest.spyOn(reports, 'downloadPortfolioReport').mockImplementation(() => {});
    renderInChinese(<App />);
    fireEvent.click(screen.getByRole('button', { name: t.home_action_monthly_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.monthly_next_holdings }));
    return { download };
}
