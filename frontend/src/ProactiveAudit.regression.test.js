import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import {
    buildExecutionPayload,
    getStoredBool,
    postPortfolioRequest,
    removeFundFromMaps
} from './hooks/workbenchHelpers';
import { buildAgentContext } from './components/agent/AgentContextBuilder';
import AgentSettingsPanel from './components/agent/AgentSettingsPanel';
import { LanguageProvider } from './LanguageContext';

beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('appLanguage', 'en');
});

afterEach(() => {
    delete global.fetch;
});

test('removeFundFromMaps clears per-fund sell exceptions and transaction fees', () => {
    const next = removeFundFromMaps('000001', {
        fundCodes: ['000001', '000002'],
        fundFees: { '000001': '0.5', '000002': '0.6' },
        fundBuyFees: { '000001': '0.15', '000002': '0.1' },
        fundSellFees: { '000001': '0.5', '000002': '0.2' },
        fundInvestmentLimits: { '000001': { daily_limit: '100' }, '000002': {} },
        fundAssetCategories: { '000001': 'equity', '000002': 'bond' },
        fundHistoryProxies: { '000001': { proxy_code: '510300', source: 'auto' } },
        pendingSells: { '000001': '500', '000002': '100' },
        redemptionLimits: { '000001': '2000', '000002': '3000' },
        addedExceptionCodes: ['000001', '000002'],
        fundSubstituteFor: { '000002': '000001' }
    });

    expect(next.fundCodes).toEqual(['000002']);
    expect(next.fundBuyFees).toEqual({ '000002': '0.1' });
    expect(next.fundSellFees).toEqual({ '000002': '0.2' });
    expect(next.pendingSells).toEqual({ '000002': '100' });
    expect(next.redemptionLimits).toEqual({ '000002': '3000' });
    expect(next.addedExceptionCodes).toEqual(['000002']);
    expect(next.fundSubstituteFor).toEqual({});
});

test('buildExecutionPayload filters out removed funds and non-finite exception values', () => {
    const payload = buildExecutionPayload({
        fundCodes: ['000002'],
        rebalanceEnabled: true,
        rebalanceTrimMode: 'to_band',
        rebalanceBand: '2',
        availableCash: '500',
        pendingProceeds: '100',
        redemptionLimits: { '000001': '1000', '000002': '2500', RiskFree: '300', '000003': 'abc' },
        pendingSells: { '000001': '400', '000002': '200', RiskFree: '   ', '000004': '' }
    }, true);

    expect(payload.redemption_limits).toEqual({ '000002': 2500, RiskFree: 300 });
    expect(payload.pending_sell_amounts).toEqual({ '000002': 200 });
});

test('postPortfolioRequest formats FastAPI 422 array details and non-JSON error responses', async () => {
    global.fetch = jest.fn()
        .mockResolvedValueOnce({
            ok: false,
            status: 422,
            json: async () => ({
                detail: [
                    { msg: 'Value error, planned_purchase_days cannot exceed planning_period_days' }
                ]
            })
        })
        .mockResolvedValueOnce({
            ok: false,
            status: 502,
            json: async () => { throw new SyntaxError('Unexpected token <'); }
        });

    await expect(postPortfolioRequest('analyze', {})).rejects.toThrow(
        'Value error, planned_purchase_days cannot exceed planning_period_days'
    );
    await expect(postPortfolioRequest('analyze', {})).rejects.toThrow('Request failed (502)');
});

test('getStoredBool safely falls back when localStorage contains corrupted JSON', () => {
    localStorage.setItem('enableCvarConstraint', '{broken');
    expect(getStoredBool('enableCvarConstraint', true)).toBe(true);
    localStorage.setItem('enableCvarConstraint', 'false');
    expect(getStoredBool('enableCvarConstraint', true)).toBe(false);
});

test('buildAgentContext drops incompatible confirmed target, sanitizes substitutes/budget, and tracks backtest freshness', () => {
    const ctx = buildAgentContext({
        language: 'zh',
        activeView: 'research',
        fundCodes: ['000002'],
        fundNames: { '000002': 'Bond Fund' },
        fundAssetCategories: { '000002': 'bond' },
        fundSubstituteFor: { '000002': '000001' },
        confirmedPoint: { weights: { '000001': 0.5, '000002': 0.3, RiskFree: 0.2 } },
        analysisResult: null,
        strategyResult: {
            inputs: 'plan-A',
            history_window: { actual_start_date: '2023-01-31', actual_end_date: '2025-12-31' },
            ideal_fixed_target: { total_invested: 12000, final_value: 13000, monthly_max_drawdown: -0.05 },
            actual_fixed_target: { total_invested: 12000, final_value: 12800, monthly_max_drawdown: -0.06 }
        },
        recommendationResult: null,
        submittedPlan: null,
        binding: null,
        planInputs: 'plan-A',
        isCurrentPlan: false,
        monthlyInvestment: '-500',
        currentCash: '1000',
        availableCash: '0',
        minimumCashReserve: '200'
    });

    expect(ctx.confirmed_target_weights).toBeNull();
    expect(ctx.assets).toEqual([
        { code: '000002', name: 'Bond Fund', category: 'bond', substitute_for: null }
    ]);
    expect(ctx.budget.monthly_budget).toBeNull();
    expect(ctx.budget.current_cash).toBe(1000);
    expect(ctx.backtest.status).toBe('current');
    expect(ctx.backtest.start_date).toBe('2023-01-31');
    expect(ctx.backtest.end_date).toBe('2025-12-31');
});

test('AgentSettingsPanel saves preset model before testing when env key has no configured model', async () => {
    const envOnlyStatus = {
        enabled: true,
        default_provider: null,
        providers: {
            gemini: {
                configured: false,
                model: null,
                default_model: 'gemini-2.5-flash',
                key_source: 'env',
                api_key_masked: 'AIza••••1234',
                base_url: null,
                use_system_proxy: false
            },
            openai: {
                configured: false,
                model: null,
                default_model: 'gpt-4.1-mini',
                key_source: 'none',
                base_url: null,
                use_system_proxy: false
            }
        }
    };
    const savedStatus = {
        ...envOnlyStatus,
        default_provider: 'gemini',
        providers: {
            ...envOnlyStatus.providers,
            gemini: { ...envOnlyStatus.providers.gemini, configured: true, model: 'gemini-2.5-flash' }
        }
    };
    global.fetch = jest.fn()
        .mockResolvedValueOnce({ ok: true, json: async () => savedStatus })
        .mockResolvedValueOnce({
            ok: true,
            json: async () => ({ ok: true, provider: 'gemini', model: 'gemini-2.5-flash', latency_ms: 35, detail: 'ok' })
        });

    render(
        <LanguageProvider>
            <AgentSettingsPanel status={envOnlyStatus} initialProvider="gemini" switchLocked={false} />
        </LanguageProvider>
    );

    fireEvent.click(screen.getByRole('button', { name: /Test connection/i }));
    await waitFor(() => expect(screen.getByText(/Connected · gemini-2\.5-flash/)).toBeVisible());
    expect(global.fetch).toHaveBeenCalledTimes(2);
    expect(global.fetch.mock.calls[0][0]).toBe('/api/agent/settings');
    expect(global.fetch.mock.calls[0][1].method).toBe('PUT');
    expect(global.fetch.mock.calls[1][0]).toBe('/api/agent/test');
});
