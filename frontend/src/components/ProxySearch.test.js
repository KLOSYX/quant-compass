import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { LanguageProvider } from '../LanguageContext';
import ProxySearch from './ProxySearch';

const history = {
    actual_start_date: '2022-12-31',
    limiting_funds: [
        { code: '016149', earliest_daily_date: '2022-09-07' },
        { code: '021189', earliest_daily_date: '2024-05-21' }
    ],
    proxy_splices: [{ fund_code: '021189', status: 'applied', proxy_code: '159687.SZ', proxy_start_date: '2022-12-30' }]
};

const response = code => ({ ok: true, json: async () => ({
    screened: 12, checked: 1, candidates: [{ proxy_code: code, proxy_name: 'Example', source: 'fund_nav',
        reason: 'peer', proxy_start_date: '2020-02-01', extension_months: 12,
        overlap_months: 22, correlation: 0.99, tracking_error: 0.003 }]
}) });

function setup(onApply = jest.fn()) {
    return render(<LanguageProvider><ProxySearch history={history}
        name={code => code} startDate="2021-12-18" endDate="2026-12-18" onApply={onApply} /></LanguageProvider>);
}

afterEach(() => {
    jest.restoreAllMocks();
    localStorage.clear();
});

test('search from current bottleneck, estimate joint extension and require confirmation', async () => {
    const fetch = jest.spyOn(global, 'fetch').mockResolvedValueOnce(response('000111')).mockResolvedValueOnce(response('000222'));
    const apply = jest.fn();
    setup(apply);
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('搜索更早的历史代理'));
    const second = await screen.findByRole('checkbox', { name: /000222/ });
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
        code: '021189', effective_start: '2022-12-30', start_date: '2021-12-18', end_date: '2026-12-18'
    });
    expect(screen.getByText(/替换 159687.SZ/)).toBeVisible();
    expect(second).not.toBeChecked();
    fireEvent.click(second);
    expect(screen.getByText(/延长 0 个月/)).toBeVisible();
    fireEvent.click(screen.getByRole('checkbox', { name: /000111/ }));
    expect(screen.getByText(/延长 12 个月/)).toBeVisible();
    fireEvent.click(second);
    expect(screen.getByText(/延长 3 个月/)).toBeVisible();
    expect(apply).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText(/确认选用 1 项/));
    expect(apply).toHaveBeenCalledWith([{ fundCode: '021189', proxyCode: '000111', source: 'fund_nav' }]);
});

test('stop ignores late results and prevents the next query', async () => {
    localStorage.setItem('appLanguage', 'en');
    let resolve;
    const fetch = jest.spyOn(global, 'fetch').mockImplementation(() => new Promise(done => { resolve = done; }));
    setup();
    fireEvent.click(screen.getByText('Find earlier proxies'));
    expect(screen.getByText('Checking candidates…')).toHaveAttribute('aria-busy', 'true');
    fireEvent.click(screen.getByText('Stop search'));
    await act(async () => resolve(response('000111')));
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('checkbox')).toBeNull();
});

test('provider failures and rejected histories do not offer an apply action', async () => {
    jest.spyOn(global, 'fetch').mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({
        ok: true, json: async () => ({ screened: 1, checked: 1, unavailable: ['profiles'],
            rejected: [{ code: '000002', reason: 'late' }], candidates: [] })
    });
    setup();
    fireEvent.click(screen.getByText('搜索更早的历史代理'));
    expect(await screen.findByText(/000002 · 未早于/)).toBeVisible();
    expect(screen.getByText(/检索失败/)).toBeVisible();
    expect(screen.getByText(/部分资料不可用/)).toBeVisible();
    expect(screen.queryByText(/确认选用/)).toBeNull();
});
