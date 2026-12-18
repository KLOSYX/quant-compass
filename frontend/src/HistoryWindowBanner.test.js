import { fireEvent, render, screen, within } from '@testing-library/react';
import HistoryWindowBanner from './components/HistoryWindowBanner';
import { LanguageProvider } from './LanguageContext';
import { strategyTranslations } from './i18n/strategyTranslations';
import { createPortfolioReportHtml } from './exportPortfolioReport';

const fund = {
    code: '021189', name: 'Global Index C', earliest_daily_date: '2024-05-21',
    recovered_start_date_if_resolved: '2022-12-31', recovered_months_if_resolved: 16,
    suggested_proxies: [{ proxy_code: '159687.SZ', proxy_name: 'Global ETF', source: 'etf_nav', estimated_extension_months: 16 }]
};
const shortWindow = {
    needs_attention: true, short_sample_level: 'warning', common_months: 32, requested_start_date: '2021-12-02',
    actual_start_date: '2024-05-31', limiting_funds: [fund], proxy_splices: []
};
const applied = {
    fund_code: '021189', proxy_code: '159687.SZ', proxy_name: 'Global ETF', status: 'applied',
    requested_source: 'auto', selected_source: 'etf_nav', fund_real_start_date: '2024-05-21',
    proxy_start_date: '2022-12-01', overlap_months: 31, monthly_correlation: 0.986, monthly_tracking_error: 0.0096
};
const rejected = {
    ...applied, status: 'rejected_quality', requested_source: 'offline_etf_price', selected_source: null,
    monthly_correlation: 0.575, monthly_tracking_error: 0.081, reason: 'Premium <quality threshold>',
    recommended_alternative_source: 'etf_nav'
};

function setup(historyWindow, language = 'en', overrides = {}) {
    localStorage.setItem('appLanguage', language);
    const actions = { onBindHistoryProxy: jest.fn(), onRemoveHistoryProxy: jest.fn(), onSubstituteChange: jest.fn() };
    render(<LanguageProvider><HistoryWindowBanner historyWindow={historyWindow}
        fundCodes={['021189', 'OLD', 'SUB']} fundNames={{ OLD: 'Older Index' }} substitutes={{ SUB: 'OLD' }}
        {...actions} {...overrides} /></LanguageProvider>);
    return actions;
}
afterEach(() => jest.restoreAllMocks());

test.each(['zh', 'en'])('opens the short window and supports all three choices in %s', async language => {
    const t = strategyTranslations[language];
    const mockFetch = jest.spyOn(global, 'fetch').mockResolvedValue({ ok: true, json: async () => ({
        catalog: { available: true, codes: 1753, first_price_date: '2020-01-02', latest_price_date: '2026-11-30' },
        items: [{ etf_code: '515080.SH', name: 'Dividend ETF', first_price_date: '2020-03-12' }]
    }) });
    const actions = setup(shortWindow, language);
    const banner = screen.getByRole('region', { name: t.history_title });
    expect(banner).toBeVisible();
    expect(banner.closest('details')).toBeNull();
    for (const value of [fund.name, fund.code, fund.earliest_daily_date, fund.recovered_start_date_if_resolved, '16',
        '32', shortWindow.requested_start_date, shortWindow.actual_start_date, t.history_cycle, t.history_keep_note]) {
        expect(banner).toHaveTextContent(value);
    }
    const suggestion = screen.getByRole('button', { name: /Global ETF/ });
    expect(suggestion).toHaveTextContent('+16');
    expect(suggestion).toHaveTextContent(t.history_etf_nav);
    fireEvent.click(suggestion);
    expect(actions.onBindHistoryProxy).toHaveBeenLastCalledWith('021189', '159687.SZ', 'etf_nav');
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '红利 ETF' } });
    const search = screen.getByRole('button', { name: t.history_search });
    fireEvent.click(search);
    expect(search).toHaveAttribute('aria-busy', 'true');
    expect(search).toBeDisabled();
    fireEvent.click(await screen.findByRole('button', { name: /Dividend ETF/ }));
    expect(search).toHaveAttribute('aria-busy', 'false');
    expect(search).toBeEnabled();
    expect(mockFetch.mock.calls[0][0]).toBe('/api/offline_etfs?q=' + encodeURIComponent('红利 ETF'));
    expect(banner).toHaveTextContent('1753 ETF · 2020-01-02 – 2026-11-30');
    expect(actions.onBindHistoryProxy).toHaveBeenLastCalledWith('021189', '515080.SH', 'auto');
    const select = screen.getByRole('combobox', { name: t.history_primary });
    expect(within(select).getAllByRole('option')).toHaveLength(2);
    fireEvent.change(select, { target: { value: 'OLD' } });
    fireEvent.click(screen.getByRole('button', { name: t.history_link }));
    expect(actions.onSubstituteChange).toHaveBeenCalledWith('021189', 'OLD');
    expect(banner.textContent).not.toMatch(/history_[a-z_]+/);
});

test.each([{ SUB: '021189' }, { '021189': 'OLD' }])('respects existing substitute links', substitutes => {
    setup(shortWindow, 'en', { substitutes });
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
});

test('does not offer a newer primary even when its proxy reaches further back', () => {
    setup({ ...shortWindow, proxy_splices: [{ ...applied, fund_code: 'OLD', fund_real_start_date: '2024-08-01' }] });
    expect(screen.queryByLabelText(strategyTranslations.en.history_primary)).not.toBeInTheDocument();
});

test('keeps older primary available when two limiting funds share the same inception date', () => {
    const tie = {
        ...shortWindow,
        fund_real_starts: { '021189': '2024-05-21', 'TIE': '2024-05-21', OLD: '2016-12-01' },
        limiting_funds: [
            { ...fund, recovered_start_date_if_resolved: '2024-05-31', recovered_months_if_resolved: 0 },
            { ...fund, code: 'TIE', name: 'Tie Fund', recovered_start_date_if_resolved: '2024-05-31', recovered_months_if_resolved: 0 }
        ]
    };
    render(<LanguageProvider><HistoryWindowBanner historyWindow={tie}
        fundCodes={['021189', 'TIE', 'OLD']} fundNames={{ OLD: 'Older Index' }} substitutes={{}}
        onBindHistoryProxy={jest.fn()} onRemoveHistoryProxy={jest.fn()} onSubstituteChange={jest.fn()} /></LanguageProvider>);
    expect(screen.getAllByRole('combobox', { name: strategyTranslations.en.history_primary })).toHaveLength(2);
});

test('renders replay truncation and translates overlap_quality_failed in UI and export', () => {
    const window = {
        ...shortWindow,
        common_months: 72,
        actual_start_date: '2020-01-31',
        replay_truncated: true,
        replay_start_date: '2024-05-31',
        replay_months: 20,
        replay_limiting_funds: [{ code: 'SUB', name: 'Late Sub', earliest_daily_date: '2024-05-21' }],
        limiting_funds: [],
        proxy_splices: [{ ...rejected, reason: 'overlap_quality_failed' }]
    };
    setup(window, 'en');
    const banner = screen.getByRole('region', { name: strategyTranslations.en.history_title });
    expect(banner).toHaveTextContent('2024-05-31');
    expect(banner).toHaveTextContent('20');
    expect(banner).toHaveTextContent(strategyTranslations.en.history_cycle);
    expect(banner).toHaveTextContent(strategyTranslations.en.history_reason_overlap_quality_failed);
    expect(banner.textContent).not.toContain('overlap_quality_failed');
    const html = createPortfolioReportHtml({ language: 'en', selectedPoint: {}, recommendationResult: {}, backtestHistoryWindow: window });
    expect(html).toContain(strategyTranslations.en.history_reason_overlap_quality_failed);
    expect(html).not.toContain('overlap_quality_failed');
});

test.each(['zh', 'en'])('renders applied and rejected provenance and localized HTML in %s', language => {
    const t = strategyTranslations[language];
    const window = { has_proxied_history: true, common_months: 64, short_sample_level: 'adequate',
        proxy_splices: [applied, { ...rejected, fund_code: 'OTHER' }] };
    const actions = setup(window, language);
    const banner = screen.getByRole('region', { name: t.history_title });
    for (const value of [t.history_adequate, t.history_applied, t.history_rejected_quality, t.history_no_splice,
        applied.proxy_code, applied.proxy_name, applied.proxy_start_date, applied.fund_real_start_date, '31',
        '0.986', '0.96%', '0.575', '8.10%', rejected.reason]) expect(banner).toHaveTextContent(value);
    fireEvent.change(screen.getByLabelText(t.history_source), { target: { value: 'offline_etf_price' } });
    expect(actions.onBindHistoryProxy).toHaveBeenLastCalledWith('021189', '159687.SZ', 'offline_etf_price');
    fireEvent.click(screen.getByRole('button', { name: t.history_switch + ' ' + t.history_etf_nav }));
    expect(actions.onBindHistoryProxy).toHaveBeenLastCalledWith('OTHER', '159687.SZ', 'etf_nav');
    fireEvent.click(screen.getAllByRole('button', { name: t.history_remove })[0]);
    expect(actions.onRemoveHistoryProxy).toHaveBeenCalledWith('021189');
    const html = createPortfolioReportHtml({ language, selectedPoint: {}, recommendationResult: {},
        analysisHistoryWindow: shortWindow, backtestHistoryWindow: window });
    for (const value of [t.history_analysis, t.history_backtest, fund.name, t.history_cycle, t.history_rejected_quality,
        t.history_no_splice, t.history_etf_nav, '0.986', '8.10%', 'Premium &lt;quality threshold&gt;']) expect(html).toContain(value);
    expect(banner.textContent + html).not.toMatch(/history_[a-z_]+/);
});

test('shows an unavailable proxy independently of sample warnings', () => {
    setup({ common_months: 67, proxy_splices: [{ ...rejected, status: 'unavailable', recommended_alternative_source: null }] });
    expect(screen.getByText(/Proxy data unavailable/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /Switch to/ })).not.toBeInTheDocument();
});

test('omits an adequate real-only window', () => {
    setup({ common_months: 67, proxy_splices: [] });
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
});

test('keeps both translation key sets in sync', () => {
    expect(Object.keys(strategyTranslations.zh).sort()).toEqual(Object.keys(strategyTranslations.en).sort());
});
