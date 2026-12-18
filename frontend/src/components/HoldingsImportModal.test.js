import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { LanguageProvider } from '../LanguageContext';
import HoldingsImportModal from './HoldingsImportModal';
import { buildHoldingsImportUpdate } from '../hooks/holdingsImportApply';
import { importTranslations } from '../i18n/importTranslations';

const mockParseResponse = {
    input_mode: 'csv',
    available_months: ['2026年11月', '2026年9月'],
    selected_month: '2026年11月',
    available_roles: ['宝宝', '家庭共享'],
    available_channels: ['京东金融', '支付宝'],
    parse_warnings: [],
    ai_status: 'not_requested',
    catalog_available: true,
    summary: {
        row_count: 5,
        fund_group_count: 2,
        fund_total: 120000,
        risk_free_total: 0,
        cash_total: 50000,
        excluded_count: 1,
        excluded_total: 98000,
        needs_review_count: 1
    },
    grouped_items: [
        {
            group_id: 'fund:review:易方达纳斯达克100ETF联接(QDII-',
            bucket: 'fund',
            status: 'needs_review',
            raw_name: '易方达纳斯达克100ETF联接(QDII-',
            category_label: '基金',
            matched_code: null,
            matched_name: null,
            in_workbench: false,
            asset_category: 'equity',
            total_amount: 10000,
            previous_amount: null,
            delta: null,
            reason: 'fund_holding',
            warning: 'truncated_name_check_share_class',
            candidates: [
                { code: '012870', name: '易方达纳斯达克100ETF联接(QDII-LOF)C', score: 0.91, in_workbench: false, asset_category: 'equity' }
            ],
            ai_suggestion: null,
            source_rows: [
                { row_id: 'r1', raw_name: '易方达纳斯达克100ETF联接(QDII-', category: '基金', channel: '京东金融', role: '宝宝', amount: 10000, updated_at: '' }
            ]
        },
        {
            group_id: 'fund:270023',
            bucket: 'fund',
            status: 'matched',
            raw_name: '广发全球精选股票(QDII)A',
            category_label: '基金',
            matched_code: '270023',
            matched_name: '广发全球精选股票(QDII)A',
            in_workbench: true,
            asset_category: 'equity',
            total_amount: 110000,
            previous_amount: 90000,
            delta: 20000,
            reason: 'fund_holding',
            warning: null,
            candidates: [],
            ai_suggestion: null,
            source_rows: [
                { row_id: 'r2', raw_name: '广发全球精选股票(QDII)A', category: '基金', channel: '京东金融', role: '宝宝', amount: 30000, updated_at: '' },
                { row_id: 'r3', raw_name: '广发全球精选股票(QDII)A', category: '基金', channel: '支付宝', role: '家庭共享', amount: 80000, updated_at: '' }
            ]
        },
        {
            group_id: 'cash:Cash',
            bucket: 'cash',
            status: 'matched',
            raw_name: '余额宝',
            category_label: '现金',
            matched_code: 'Cash',
            matched_name: 'Cash',
            in_workbench: true,
            asset_category: 'cash_equivalent',
            total_amount: 50000,
            previous_amount: 20000,
            delta: 30000,
            reason: 'liquid_cash',
            warning: null,
            candidates: [],
            ai_suggestion: null,
            source_rows: [
                { row_id: 'r4', raw_name: '余额宝', category: '现金', channel: '支付宝', role: '家庭共享', amount: 50000, updated_at: '' }
            ]
        },
        {
            group_id: 'exclude:ex:公积金:r5',
            bucket: 'exclude',
            status: 'excluded',
            raw_name: '公积金',
            category_label: '住房公积金',
            matched_code: null,
            matched_name: '公积金',
            in_workbench: false,
            asset_category: 'other',
            total_amount: 98000,
            previous_amount: null,
            delta: null,
            reason: 'non_investable_asset',
            warning: null,
            candidates: [],
            ai_suggestion: null,
            source_rows: [
                { row_id: 'r5', raw_name: '公积金', category: '住房公积金', channel: '公积金', role: '宝宝', amount: 98000, updated_at: '' }
            ]
        }
    ],
    unmatched_existing_holdings: [
        { code: '000300', name: '沪深300旧持仓', current_amount: 5000 }
    ]
};

beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('appLanguage', 'zh');
    global.fetch = jest.fn().mockResolvedValue({
        ok: true,
        json: async () => mockParseResponse
    });
});

afterEach(() => {
    delete global.fetch;
});

test('import modal blocks confirm until ambiguous truncated fund is resolved, then commits confirmed totals', async () => {
    const onConfirm = jest.fn();
    const onClose = jest.fn();

    render(
        <LanguageProvider>
            <HoldingsImportModal
                open
                onClose={onClose}
                fundCodes={['270023', '000300']}
                fundNames={{ '270023': '广发全球精选股票(QDII)A', '000300': '沪深300旧持仓' }}
                initialHoldings={{ '270023': '90000', '000300': '5000' }}
                currentCash="20000"
                hasConfirmedTarget
                targetHasRiskFree={false}
                onConfirmImport={onConfirm}
            />
        </LanguageProvider>
    );

    fireEvent.click(screen.getByRole('tab', { name: /粘贴文本/ }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '资产名称,2026年11月\n广发,110000' } });
    const parse = screen.getByRole('button', { name: /开始智能解析/ });
    fireEvent.click(parse);
    expect(parse).toHaveAttribute('aria-busy', 'true');
    expect(parse).toBeDisabled();

    // Confirm button MUST be disabled while 1 needs_review item is unresolved
    await waitFor(() => expect(screen.getByRole('button', { name: /尚有 1 项待人工核对/ })).toBeDisabled());
    expect(screen.getByText(/以下现有非零持仓未出现在本次导入文件中/)).toBeInTheDocument();

    // Select verified candidate for the truncated fund
    const candidateSelect = screen.getByLabelText(/请选择已核验的真实基金代码/);
    fireEvent.change(candidateSelect, { target: { value: '012870' } });

    // Target protection notice appears when a new fund is checked for pool addition
    await waitFor(() => expect(screen.getByText(/不会自动修改您已确认的长期目标/)).toBeInTheDocument());

    const confirmBtn = screen.getByRole('button', { name: /确认写入持仓与现金/ });
    expect(confirmBtn).toBeEnabled();
    fireEvent.click(confirmBtn);

    expect(onConfirm).toHaveBeenCalledTimes(1);
    const committed = onConfirm.mock.calls[0][0];
    expect(committed.cashAmount).toBe(50000);
    expect(committed.applyCash).toBe(true);
    expect(committed.unmatchedDecisions).toEqual({ '000300': 'keep' });
    expect(committed.fundEntries).toEqual(expect.arrayContaining([
        expect.objectContaining({ code: '270023', amount: 110000 }),
        expect.objectContaining({ code: '012870', amount: 10000, addToPool: true })
    ]));
    expect(onClose).toHaveBeenCalled();
});

test('buildHoldingsImportUpdate preserves unmatched holdings by default and adds opted-in funds cleanly', () => {
    const next = buildHoldingsImportUpdate(
        {
            fundCodes: ['270023', '000300'],
            fundNames: { '270023': 'GF', '000300': 'HS300' },
            fundAssetCategories: { '270023': 'equity', '000300': 'equity' },
            fundFees: {},
            fundInvestmentLimits: {},
            initialHoldings: { '270023': '90000', '000300': '5000' },
            currentCash: '20000'
        },
        {
            fundEntries: [
                { code: '270023', name: '广发全球精选', amount: 110000, assetCategory: 'equity', addToPool: false },
                { code: '012870', name: '易方达纳斯达克C', amount: 10000, assetCategory: 'equity', addToPool: true }
            ],
            riskFreeAmount: null,
            cashAmount: 50000,
            applyCash: true,
            unmatchedDecisions: { '000300': 'keep' }
        }
    );
    expect(next.nextInitialHoldings).toEqual({ '270023': '110000', '000300': '5000', '012870': '10000' });
    expect(next.nextCurrentCash).toBe('50000');
    expect(next.nextFundCodes).toEqual(['270023', '000300', '012870']);
    expect(next.addedCodes).toEqual(['012870']);
});

test('role filtering does not silently zero cash/holdings and resolving unmatched fund prevents wipe', async () => {
    const onConfirm = jest.fn();
    const onClose = jest.fn();
    const responseWithUnmatchedOverlap = {
        ...mockParseResponse,
        unmatched_existing_holdings: [
            { code: '012870', name: '易方达纳斯达克C', current_amount: 8000 },
            { code: '000300', name: '沪深300旧持仓', current_amount: 5000 }
        ]
    };
    global.fetch = jest.fn().mockResolvedValue({
        ok: true,
        json: async () => responseWithUnmatchedOverlap
    });

    const { rerender } = render(
        <LanguageProvider>
            <HoldingsImportModal
                open
                onClose={onClose}
                fundCodes={['270023', '000300', '012870']}
                fundNames={{ '270023': '广发全球精选股票(QDII)A', '000300': '沪深300旧持仓', '012870': '易方达纳斯达克C' }}
                initialHoldings={{ '270023': '90000', '000300': '5000', '012870': '8000' }}
                currentCash="20000"
                hasConfirmedTarget
                targetHasRiskFree={false}
                onConfirmImport={onConfirm}
            />
        </LanguageProvider>
    );

    fireEvent.click(screen.getByRole('tab', { name: /粘贴文本/ }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '资产名称,2026年11月\n广发,110000' } });
    fireEvent.click(screen.getByRole('button', { name: /开始智能解析/ }));

    await waitFor(() => expect(screen.getByText(/易方达纳斯达克C/)).toBeInTheDocument());

    // Unchecking 家庭共享 filters out the Cash row (50000 -> 0); Cash MUST NOT be zeroed on confirm
    fireEvent.click(screen.getByLabelText('家庭共享'));
    // Resolve 012870 which was also in unmatched_existing_holdings
    fireEvent.change(screen.getByLabelText(/请选择已核验的真实基金代码/), { target: { value: '012870' } });

    // 012870 should dynamically disappear from unmatched_existing_holdings
    await waitFor(() => expect(screen.queryByRole('radio', { name: /保留原值 ¥8000.00/ })).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /确认写入持仓与现金/ }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    const plan = onConfirm.mock.calls[0][0];
    expect(plan.applyCash).toBe(false);
    expect(plan.unmatchedDecisions).toEqual({ '000300': 'keep' });

    // Defensive check in buildHoldingsImportUpdate: unmatched zero NEVER overwrites imported code
    const applied = buildHoldingsImportUpdate(
        {
            fundCodes: ['012870'],
            fundNames: { '012870': 'NDX' },
            fundAssetCategories: { '012870': 'equity' },
            fundFees: {},
            fundInvestmentLimits: {},
            initialHoldings: { '012870': '8000' },
            currentCash: '20000'
        },
        {
            fundEntries: [{ code: '012870', name: 'NDX', amount: 10000, assetCategory: 'equity', addToPool: false }],
            riskFreeAmount: null,
            cashAmount: 0,
            applyCash: false,
            unmatchedDecisions: { '012870': 'zero' }
        }
    );
    expect(applied.nextInitialHoldings['012870']).toBe('10000');
    expect(applied.nextCurrentCash).toBe('20000');

    // Closing and reopening resets stale draft back to input stage
    rerender(
        <LanguageProvider>
            <HoldingsImportModal open={false} onClose={onClose} fundCodes={[]} fundNames={{}} initialHoldings={{}} currentCash="0" onConfirmImport={onConfirm} />
        </LanguageProvider>
    );
    rerender(
        <LanguageProvider>
            <HoldingsImportModal open onClose={onClose} fundCodes={[]} fundNames={{}} initialHoldings={{}} currentCash="0" onConfirmImport={onConfirm} />
        </LanguageProvider>
    );
    expect(screen.getByRole('button', { name: /开始智能解析/ })).toBeInTheDocument();
});

test('importTranslations Chinese and English keys and placeholders match 100%', () => {
    const { zh, en } = importTranslations;
    expect(Object.keys(zh).sort()).toEqual(Object.keys(en).sort());
    for (const key of Object.keys(en)) {
        expect(zh[key]).toMatch(/\S/);
        expect((en[key].match(/\{[^}]+\}/g) || []).sort()).toEqual((zh[key].match(/\{[^}]+\}/g) || []).sort());
    }
});
