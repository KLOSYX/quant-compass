import { fireEvent, render, screen } from '@testing-library/react';
import App from './App';
import { LanguageProvider } from './LanguageContext';
import { ledgerTranslations } from './i18n/ledgerTranslations';
import HistoryReview from './components/HistoryReview';

vi.mock('echarts-for-react', () => ({ default: () => <div /> }));
const t = ledgerTranslations.zh;
const windowData = {
    actual_start_date: '2023-01-31', actual_end_date: '2025-12-31',
    common_months: 36, limiting_funds: [], proxy_splices: []
};

afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
});

test('failed checks pause for review, retry and invalidate on date change', async () => {
    localStorage.setItem('fundCodes', '["A"]');
    localStorage.setItem('fundNames', '{"A":"Alpha"}');
    localStorage.setItem('startDate', '2023-01-01');
    localStorage.setItem('endDate', '2025-12-31');
    const requests = vi.spyOn(global, 'fetch').mockRejectedValueOnce(new Error('offline'))
        .mockResolvedValueOnce({ ok: true, json: async () => ({ history_window: windowData }) });
    render(<LanguageProvider><App /></LanguageProvider>);
    fireEvent.click(screen.getByRole('button', { name: t.home_start_setup_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    const checking = screen.getByRole('button', { name: t.review_checking });
    expect(checking).toBeDisabled();
    expect(checking).toHaveAttribute('aria-busy', 'true');
    expect(await screen.findByText(t.review_unknown)).toBeVisible();
    expect(checking).toHaveAttribute('aria-busy', 'false');
    fireEvent.click(screen.getByRole('button', { name: t.review_retry }));
    expect(checking).toHaveAttribute('aria-busy', 'true');
    expect(await screen.findByText(t.review_complete)).toBeVisible();
    expect(checking).toHaveAttribute('aria-busy', 'false');
    expect(screen.getByText(t.review_none)).toBeVisible();
    expect(screen.getAllByText(/36 个月/)).toHaveLength(2);
    expect(requests.mock.calls.map(([url]) => url)).toEqual(['/api/check_history', '/api/check_history']);
    fireEvent.change(document.querySelector('.date-range-drawer input'), { target: { value: '2024-01-01' } });
    expect(screen.queryByTestId('confirm-history')).not.toBeInTheDocument();
});

test.each(['zh', 'en'])('distinguish real, applied, unnecessary and rejected history in %s', lang => {
    localStorage.setItem('appLanguage', lang);
    const labels = ledgerTranslations[lang];
    const historyWindow = { ...windowData,
        limiting_funds: [{ code: 'A', earliest_daily_date: '2023-01-12' }],
        proxy_splices: [
            { fund_code: 'A', proxy_code: 'X', status: 'rejected_quality' },
            { fund_code: 'B', proxy_code: 'Y', status: 'applied', fund_real_start_date: '2024-05-01' },
            { fund_code: 'C', proxy_code: 'Z', status: 'applied', fund_real_start_date: '2022-03-04' }
        ] };
    render(<LanguageProvider><HistoryReview check={{ funds: [], historyWindow }}
        startDate="2021-01-01" endDate="2026-03-01" substitutes={{ D: 'A' }} /></LanguageProvider>);
    const review = screen.getByRole('region');
    expect(review).toHaveTextContent(labels.review_gap.replace('{n}', 26));
    expect(review).toHaveTextContent(labels.review_end_short);
    expect(review).toHaveTextContent('2025-12-31 → 2026-02-28');
    expect(screen.getByText(/A ← X/)).toHaveTextContent(labels.review_rejected);
    expect(screen.getByText(/C ← Z/)).toHaveTextContent(labels.review_not_needed);
    expect(screen.getByText(labels.review_used).parentElement).toHaveTextContent('B ← Y');
    expect(screen.getByText(/· D/)).toHaveTextContent(labels.review_excluded);
});

test('the proxy adds 17 months but still sets the common start, excluding the partial last month', () => {
    const historyWindow = {
        actual_start_date: '2022-12-31', actual_end_date: '2026-11-30', common_months: 48,
        is_truncated: true, truncated_months: 12,
        limiting_funds: [
            { code: '021189', earliest_daily_date: '2024-05-21' },
            { code: '016149', earliest_daily_date: '2022-09-07' }
        ],
        proxy_splices: [{ fund_code: '021189', status: 'applied', proxy_code: '159687.SZ',
            proxy_start_date: '2022-12-30', fund_real_start_date: '2024-05-21' }]
    };
    render(<LanguageProvider><HistoryReview check={{ funds: [], historyWindow }}
        startDate="2021-12-18" endDate="2026-12-18" /></LanguageProvider>);
    const review = screen.getByRole('region');
    expect(review).toHaveTextContent('60 个月');
    expect(review).toHaveTextContent('48 个月');
    expect(review).toHaveTextContent('缺少 12 个月');
    expect(review).toHaveTextContent('2021-12 至 2022-11');
    expect(review).toHaveTextContent('2026-12-18 尚未到月末');
    expect(review).not.toHaveTextContent(t.review_end_short);
    const primary = screen.getByText('021189').closest('li');
    expect(primary).toHaveTextContent('决定共同起点');
    expect(primary).toHaveTextContent('向前补了 17 个月');
    expect(primary).toHaveTextContent('仍缺 12 个月');
    expect(primary).toHaveTextContent('2022-12-30');
    const other = screen.getByText('016149').closest('li');
    expect(other).not.toHaveTextContent('决定共同起点');
    expect(other).toHaveTextContent('仍缺 9 个月');
});

test('a failed search confirmation preserves the previous proxy and prevents stale analysis', async () => {
    const previous = { '021189': { proxy_code: '159687.SZ', source: 'etf_nav' } };
    localStorage.setItem('fundCodes', '["021189"]');
    localStorage.setItem('fundNames', '{"021189":"Example"}');
    localStorage.setItem('fundHistoryProxies', JSON.stringify(previous));
    localStorage.setItem('startDate', '2021-01-01');
    localStorage.setItem('endDate', '2025-12-31');
    const history = { ...windowData, limiting_funds: [{ code: '021189', earliest_daily_date: '2024-05-21' }],
        proxy_splices: [{ fund_code: '021189', status: 'applied', proxy_start_date: '2023-01-01', proxy_code: '159687.SZ' }] };
    const candidate = { proxy_code: '000111', proxy_name: 'Example A', source: 'fund_nav', reason: 'share',
        proxy_start_date: '2021-01-01', extension_months: 24, overlap_months: 25, correlation: 0.98, tracking_error: 0.01 };
    const ok = json => ({ ok: true, json: async () => json });
    vi.spyOn(global, 'fetch').mockResolvedValueOnce(ok({ history_window: history }))
        .mockResolvedValueOnce(ok({ candidates: [candidate], checked: 1, screened: 1 }))
        .mockResolvedValueOnce(ok({ history_window: history }));
    render(<LanguageProvider><App /></LanguageProvider>);
    fireEvent.click(screen.getByRole('button', { name: t.home_start_setup_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByText('搜索更早的历史代理'));
    fireEvent.click(await screen.findByRole('checkbox', { name: /000111/ }));
    expect(screen.queryByTestId('confirm-history')).toBeNull();
    fireEvent.click(screen.getByText(/确认选用 1 项/));
    expect(await screen.findByText(/已保留原设置/)).toBeVisible();
    expect(JSON.parse(localStorage.getItem('fundHistoryProxies'))).toEqual(previous);
});

test('tied start dates share the same gap and leap day counts as a complete month-end', () => {
    const historyWindow = {
        actual_start_date: '2024-01-31', actual_end_date: '2024-02-29', common_months: 2,
        limiting_funds: [{ code: 'A', earliest_daily_date: '2024-01-01' },
            { code: 'B', earliest_daily_date: '2024-01-22' }]
    };
    render(<LanguageProvider><HistoryReview check={{ funds: [], historyWindow }}
        startDate="2023-11-15" endDate="2024-02-29" /></LanguageProvider>);
    const review = screen.getByRole('region');
    expect(screen.getAllByText(t.review_sets_start)).toHaveLength(2);
    expect(review).toHaveTextContent('缺少 2 个月');
    expect(review).not.toHaveTextContent('尚未到月末');
    expect(review).not.toHaveTextContent(t.review_end_short);
});
