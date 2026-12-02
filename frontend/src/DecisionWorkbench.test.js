import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import MonthlyRecommendation from './MonthlyRecommendation';
import { LanguageProvider } from './LanguageContext';
import { translations } from './i18n/translations';
import { strategyTranslations } from './i18n/strategyTranslations';
import * as reports from './exportPortfolioReport';

jest.mock('echarts-for-react', () => () => <div />);

const t = translations.zh;
const strategy = strategyTranslations.zh;
const renderInChinese = component => render(<LanguageProvider>{component}</LanguageProvider>);
const response = body => ({ ok: true, json: async () => body });

beforeEach(() => localStorage.clear());
afterEach(() => jest.restoreAllMocks());

test('opens the saved budget and sends only the monthly request, restoring both execution settings on reload', async () => {
    const weights = { A: 0.7, RiskFree: 0.3 };
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights }));
    localStorage.setItem('monthlyInvestment', '240');
    localStorage.setItem('initialHoldings', JSON.stringify({ A: '600', RiskFree: '300' }));
    localStorage.setItem('currentCash', '37');
    const fetchMock = jest.spyOn(global, 'fetch').mockResolvedValue(response({ ...plan(37), fund_names: { A: 'Fund A' } }));
    const first = renderInChinese(<App />);
    const rail = within(screen.getByRole('navigation', { name: t.workflow_label }));
    expect(rail.getByRole('button', { name: t.workflow_budget })).toHaveAttribute('aria-current', 'step');
    expect(rail.getByRole('button', { name: new RegExp(t.workflow_frontier) })).toBeEnabled();
    expect(screen.getByRole('radio', { name: strategy.mode_allow_sales })).toBeChecked();
    expect(screen.getByLabelText('RiskFree')).toHaveValue(300);
    fireEvent.click(screen.getByRole('button', { name: t.start_analysis_btn }));
    await screen.findByRole('region', { name: t.recommend_title });
    expect(screen.getByLabelText('Fund A')).toHaveValue(600);

    fireEvent.click(screen.getByLabelText(strategy.mode_new_funds));
    expect(screen.getByText(t.workbench_plan_stale)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: t.expand_advanced }));
    fireEvent.click(screen.getByText(t.settings_model).closest('summary'));
    fireEvent.change(screen.getByLabelText(strategy.rebalance_trim_mode), { target: { value: 'to_target' } });
    first.unmount();

    renderInChinese(<App />);
    expect(screen.getByLabelText(strategy.mode_new_funds)).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: t.expand_advanced }));
    fireEvent.click(screen.getByText(t.settings_model).closest('summary'));
    expect(screen.getByLabelText(strategy.rebalance_trim_mode)).toHaveValue('to_target');
    fireEvent.click(screen.getByRole('button', { name: t.start_analysis_btn }));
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
    expect(screen.getByText(t.workbench_empty_assets)).toBeVisible();
    expect(screen.getByRole('button', { name: t.analyze_btn })).toBeDisabled();
    const rail = screen.getByRole('navigation', { name: t.workflow_label });
    expect(within(rail).getByRole('button', { name: t.workflow_assets })).toHaveAttribute('aria-current', 'step');
    expect(within(rail).getByRole('button', { name: t.workflow_frontier })).toBeDisabled();

    fireEvent.change(screen.getByLabelText(t.add_fund_label), { target: { value: ' A ' } });
    fireEvent.click(screen.getByRole('button', { name: t.add_btn, exact: true }));
    expect(await screen.findByText('Fund A')).toBeVisible();
    expect(screen.queryByText(t.workbench_empty_assets)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: t.analyze_btn })).toBeEnabled();

    const oneYear = screen.getByRole('button', { name: t.last_1_year });
    fireEvent.click(oneYear);
    expect(oneYear).toHaveAttribute('aria-pressed', 'true');
    fireEvent.change(screen.getByLabelText(t.start_date), { target: { value: '2022-01-01' } });
    expect(oneYear).toHaveAttribute('aria-pressed', 'false');
});

test('updates the workflow and places the monthly decision before backtests', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A' }));
    const analysis = {
        efficient_frontier: [{ risk: 0.1, return: 0.05, weights: { A: 1 } }],
        recommended_point_index: 0,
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
    const rail = within(screen.getByRole('navigation', { name: t.workflow_label }));
    fireEvent.click(screen.getByRole('button', { name: t.analyze_btn }));
    const confirm = await screen.findByRole('button', { name: t.target_confirm_switch });
    await waitFor(() => expect(rail.getByRole('button', { name: t.workflow_frontier })).toHaveAttribute('aria-current', 'step'));
    expect(rail.getByRole('button', { name: t.workflow_budget })).toBeDisabled();
    const researchSummary = screen.getByText(t.workbench_research_details);
    const research = researchSummary.closest('details');
    expect(research).not.toHaveAttribute('open');
    fireEvent.click(researchSummary);
    expect(research).toHaveAttribute('open');
    expect(within(research).getByText(t.asset_diagnostics_title)).toBeVisible();

    fireEvent.click(confirm);
    const holdingsStep = rail.getByRole('button', { name: t.workflow_budget });
    expect(holdingsStep).toHaveAttribute('aria-current', 'step');
    expect(screen.getByText(t.workbench_confirmed_target, { selector: 'h4' })).toBeVisible();
    fireEvent.change(screen.getByLabelText(t.monthly_budget), { target: { value: '120' } });
    fireEvent.click(screen.getByLabelText(strategy.mode_new_funds));
    fireEvent.click(screen.getByRole('button', { name: t.expand_advanced }));
    fireEvent.click(screen.getByText(t.settings_model).closest('summary'));
    fireEvent.change(screen.getByLabelText(strategy.rebalance_trim_mode), { target: { value: 'to_target' } });
    fireEvent.click(screen.getByRole('button', { name: t.start_analysis_btn }));
    const decision = await screen.findByRole('region', { name: t.recommend_title });
    const history = await screen.findByRole('heading', { name: t.backtest_compare });
    const requests = fetchMock.mock.calls.filter(([url]) => url !== '/api/analyze');
    expect(requests.filter(([url]) => url === '/api/backtest_strategies')).toHaveLength(2);
    requests.forEach(([, options]) => expect(JSON.parse(options.body)).toMatchObject({
        rebalance_enabled: false, rebalance_trim_mode: 'to_target'
    }));
    expect(decision.compareDocumentPosition(history) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const executionStep = rail.getByRole('button', { name: t.workflow_recommendation });
    await waitFor(() => expect(executionStep).toHaveAttribute('aria-current', 'step'));
    expect(executionStep).toHaveAttribute('aria-controls', 'step-recommendation');
    decision.scrollIntoView = jest.fn();
    fireEvent.click(executionStep);
    expect(decision).toHaveFocus();
    expect(decision.scrollIntoView).toHaveBeenCalledWith({ block: 'start' });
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

    const exposure = screen.getByRole('region', { name: t.workbench_category_exposure });
    const equity = within(exposure).getByRole('row', { name: /股票权益/ });
    expect(within(equity).getAllByRole('cell').map(cell => cell.textContent)).toEqual(['24.20%', '82.40%', '66.60%']);
    expect(parseFloat(within(equity).getByText('82.40%').nextElementSibling.firstChild.style.width)).toBe(82.4);
    const trades = within(screen.getByRole('region', { name: t.workbench_trade_table }));
    expect(trades.getByRole('columnheader', { name: t.workbench_executable_weight })).toBeVisible();
    const cells = row => within(trades.getByRole('row', { name: row })).getAllByRole('cell').map(cell => cell.textContent);
    expect(cells(/^Fund A/)).toEqual(['Fund A', t.action_buy, '¥10.00', '¥50.00', '¥-12.30', '¥60.00', '—', '17.10%', 'API reason']);
    expect(cells(/^Cash/).slice(5, 8)).toEqual(['¥35.00', '—', '0.00%']);
    expect(cells(/^Pending proceeds/)[7]).toBe('—');
    expect(screen.getByText(/现金储备缺口: ¥40.00/)).toBeVisible();
    expect(screen.getByText(t.risk_preference_exceeded_warning)).toBeVisible();

    const summary = screen.getByText(t.workbench_risk_details);
    const details = summary.closest('details');
    expect(details).not.toHaveAttribute('open');
    fireEvent.click(summary);
    expect(details).toHaveAttribute('open');
    expect(within(details).getByText(/123/)).toBeVisible();
});

test('exports a single submitted account snapshot and invalidates it after an edit', async () => {
    const { cash, submit, download } = await setupAccount();
    fireEvent.click(submit);
    fireEvent.click(await screen.findByRole('button', { name: t.export_report }));
    expect(download).toHaveBeenLastCalledWith(expect.objectContaining({
        currentCash: 370,
        initialHoldings: { A: 6000 },
        recommendationResult: expect.objectContaining({ projected_cash: 370.01 })
    }));

    fireEvent.change(cash, { target: { value: '371' } });
    expect(screen.getByText(t.workbench_plan_stale)).toBeVisible();
    expect(screen.queryByRole('button', { name: t.export_report })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: t.recommend_title })).not.toBeInTheDocument();

    fireEvent.click(submit);
    fireEvent.click(await screen.findByRole('button', { name: t.export_report }));
    expect(screen.queryByText(t.workbench_plan_stale)).not.toBeInTheDocument();
    expect(download).toHaveBeenLastCalledWith(expect.objectContaining({
        currentCash: 371,
        recommendationResult: expect.objectContaining({ projected_cash: 371.01 })
    }));
});

test('keeps a response stale when the account changes before it arrives', async () => {
    let complete;
    const waitForResponse = new Promise(resolve => { complete = resolve; });
    const { cash, submit } = await setupAccount(() => waitForResponse);
    fireEvent.click(submit);
    fireEvent.change(cash, { target: { value: '371' } });
    await act(async () => complete(response(plan(370.01))));
    expect(screen.getByText(t.workbench_plan_stale)).toBeVisible();
    expect(screen.queryByRole('button', { name: t.export_report })).not.toBeInTheDocument();
    expect(submit).toBeEnabled();
});

const plan = projectedCash => ({
    monthly_budget: 240, recommended_monthly_investment: 200, projected_cash: projectedCash, fund_advice: []
});

async function setupAccount(recommend = inputs => response(plan(inputs.current_cash === 370 ? 370.01 : 371.01))) {
    const target = { weights: { A: 1 } };
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A' }));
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
    fireEvent.click(screen.getByRole('button', { name: t.analyze_btn }));
    const submit = await screen.findByRole('button', { name: t.start_analysis_btn });
    return { cash: screen.getByLabelText(t.current_cash), submit, download };
}
