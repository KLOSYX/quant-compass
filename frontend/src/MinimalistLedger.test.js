import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import { LanguageProvider } from './LanguageContext';
import { ledgerTranslations } from './i18n/ledgerTranslations';
import { translations } from './i18n/translations';

vi.mock('echarts-for-react', () => ({ default: () => <div data-testid="mock-echarts" /> }));

const renderApp = () => render(<LanguageProvider><App /></LanguageProvider>);

beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
});

test('ledgerTranslations maintains identical non-empty zh and en keys and placeholders', () => {
    const { zh, en } = ledgerTranslations;
    expect(Object.keys(zh).sort()).toEqual(Object.keys(en).sort());
    for (const key of Object.keys(en)) {
        expect(zh[key].trim()).not.toBe('');
        expect(en[key].trim()).not.toBe('');
        expect((zh[key].match(/\{[^}]+\}/g) || []).sort()).toEqual((en[key].match(/\{[^}]+\}/g) || []).sort());
    }
});

test('shows 3-step onboarding card for first-time users without a confirmed target', () => {
    renderApp();
    expect(screen.getByText(ledgerTranslations.zh.home_welcome_title)).toBeVisible();
    expect(screen.getByText(ledgerTranslations.zh.home_step1_title)).toBeVisible();
    expect(screen.getByText(ledgerTranslations.zh.home_step2_title)).toBeVisible();
    expect(screen.getByText(ledgerTranslations.zh.home_step3_title)).toBeVisible();
    expect(screen.getByRole('button', { name: ledgerTranslations.zh.home_start_setup_cta })).toBeVisible();
});

test('shows minimalist home snapshot and routes cleanly to Monthly Wizard with checkable action cards', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B', 'C']));
    localStorage.setItem('fundNames', JSON.stringify({ A: '稳健债基', B: '沪深300', C: '闲置标的' }));
    localStorage.setItem('fundAssetCategories', JSON.stringify({ A: 'bond', B: 'equity', C: 'gold' }));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights: { A: 0.6, B: 0.4, C: 0 } }));
    localStorage.setItem('initialHoldings', JSON.stringify({ A: '6000', B: '3000', C: '0' }));
    localStorage.setItem('currentCash', '1000');
    localStorage.setItem('monthlyInvestment', '2000');

    const fetchMock = vi.spyOn(global, 'fetch').mockResolvedValue({
        ok: true,
        json: async () => ({
            recommended_monthly_investment: 1800,
            monthly_budget: 2000,
            transaction_fees: 2.7,
            projected_cash: 1200,
            cash_reserve_shortfall: 0,
            fund_advice: [
                { code: 'A', name: '稳健债基', action: 'buy', amount: 800, buy_fee: 0.8, executable_holding: 6799.2, executable_weight: 0.6, reason: '补充债基目标比例' },
                { code: 'B', name: '沪深300', action: 'buy', amount: 1000, buy_fee: 1.9, executable_holding: 3998.1, executable_weight: 0.35, reason: '补充权益目标比例' },
                { code: 'C', name: '闲置标的', action: 'hold', amount: 0, current_holding: 0, executable_holding: 0, reason: '目标权重为 0' },
                { code: 'Cash', name: '现金', action: 'hold', amount: 0, executable_holding: 1200, reason: '留作备用金' }
            ]
        })
    });

    renderApp();
    // Homepage shows last recorded total (6000 + 3000 + 1000 = 10,000.00) and separated buckets
    expect(screen.getByText('¥10,000.00')).toBeVisible();
    expect(screen.getByText('¥9,000.00')).toBeVisible();
    expect(screen.getByText('¥1,000.00')).toBeVisible();

    // Enter Monthly Wizard Step 1
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.home_action_monthly_cta }));
    expect(screen.getByLabelText(ledgerTranslations.zh.monthly_cash_label)).toHaveValue(1000);
    expect(screen.getByLabelText(ledgerTranslations.zh.monthly_budget_label)).toHaveValue(2000);

    // Step 2 collapses 0-holding & 0-weight fund C
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.monthly_next_holdings }));
    expect(screen.getByLabelText('稳健债基')).toHaveValue(6000);
    expect(screen.getByLabelText('沪深300')).toHaveValue(3000);
    const otherDrawer = screen.getByText(/展开其他未持有且目标为 0% 的基金（1 只）/).closest('details');
    expect(otherDrawer).not.toHaveAttribute('open');

    // Generate checklist — ONLY calls /api/current_recommendation (no backtest!)
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.monthly_generate_cta }));
    await screen.findByRole('heading', { name: translations.zh.recommend_title });
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(['/api/current_recommendation']);

    // Check off action cards updates completion counter
    expect(screen.getByText('已完成 0 / 2 项操作')).toBeVisible();
    fireEvent.click(screen.getByRole('checkbox', { name: /标记完成 稳健债基/ }));
    expect(screen.getByText('已完成 1 / 2 项操作')).toBeVisible();

    // Reconciliation table is collapsed by default
    expect(screen.getByTestId('reconciliation-drawer')).not.toHaveAttribute('open');
});

test('renders plain-language goal candidate cards and keeps Pro View collapsed by default', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B']));
    localStorage.setItem('fundNames', JSON.stringify({ A: '沪深300', B: '国债ETF' }));
    localStorage.setItem('fundAssetCategories', JSON.stringify({ A: 'equity', B: 'bond' }));

    vi.spyOn(global, 'fetch').mockResolvedValue({
        ok: true,
        json: async () => ({
            efficient_frontier: [{ weights: { A: 0.4, B: 0.6 }, risk: 0.08, return: 0.05 }],
            recommended_point_index: 0,
            target_candidates: {
                default_candidate_id: 'hierarchical_correlation',
                candidates: {
                    hierarchical_correlation: {
                        id: 'hierarchical_correlation',
                        weights: { A: 0.4, B: 0.6 },
                        risk_audit: {
                            category_contributions: [{ category: 'equity', high_concentration: true }],
                            worst_historical_months: [{ month: '2020-03', portfolio_return: -0.045 }],
                            deterministic_stress_scenarios: [{ id: 'equity_down_15', loss_per_100k: 6000 }]
                        }
                    },
                    mvo_minimum_variance: {
                        id: 'mvo_minimum_variance',
                        weights: { A: 0.2, B: 0.8 },
                        risk_audit: {
                            deterministic_stress_scenarios: [{ id: 'equity_down_15', loss_per_100k: 3000 }]
                        }
                    }
                }
            }
        })
    });

    renderApp();
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.home_start_setup_cta }));
    // Per-fund fees & limits are collapsed by default on light fund cards
    expect(screen.queryByPlaceholderText('0.15')).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: ledgerTranslations.zh.goal_fund_settings_toggle })[0]);
    expect(screen.getByPlaceholderText('0.15')).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    await waitFor(() => expect(screen.getByText(ledgerTranslations.zh.goal_cand_hierarchical_correlation_title)).toBeVisible());
    expect(screen.getByText(ledgerTranslations.zh.goal_cand_mvo_minimum_variance_title)).toBeVisible();
    expect(screen.getByText(/¥6,000\.00/)).toBeVisible();
    expect(screen.getByText(/-4\.5%/)).toBeVisible();

    const proView = screen.getByTestId('goal-pro-view');
    expect(proView).not.toHaveAttribute('open');
    expect(within(proView).getByTestId('mock-echarts')).toBeInTheDocument();
});

test('pre-checks all short-history funds before analyzing, applies batch choice once, and never re-prompts rejected proxies', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['OLD', 'NEW1', 'NEW2']));
    localStorage.setItem('fundNames', JSON.stringify({ OLD: '老基金', NEW1: '新基一', NEW2: '新基二' }));

    const calls = [];
    vi.spyOn(global, 'fetch').mockImplementation(async (url, options) => {
        const body = JSON.parse(options.body);
        calls.push({ url, body });
        if (url === '/api/check_history' && !body.history_proxies.NEW1) {
            return {
                ok: true,
                json: async () => ({
                    fund_names: { OLD: '老基金', NEW1: '新基一', NEW2: '新基二' },
                    history_window: {
                        needs_attention: true,
                        limiting_funds: [
                            { code: 'NEW1', name: '新基一', earliest_daily_date: '2025-02-01', suggested_proxies: [{ proxy_code: '159001.SZ', proxy_name: '老ETF一', source: 'auto' }] },
                            { code: 'NEW2', name: '新基二', earliest_daily_date: '2024-06-01', suggested_proxies: [{ proxy_code: '510002.SH', proxy_name: '老ETF二', source: 'auto' }] }
                        ]
                    }
                })
            };
        }
        return {
            ok: true,
            json: async () => ({
                efficient_frontier: [{ weights: { OLD: 0.5, NEW1: 0.3, NEW2: 0.2 }, risk: 0.1, return: 0.05 }],
                recommended_point_index: 0,
                history_window: {
                    needs_attention: true,
                    limiting_funds: [
                        {
                            code: 'NEW1', name: '新基一', earliest_daily_date: '2025-02-01',
                            active_proxy: { fund_code: 'NEW1', status: 'rejected_quality' },
                            suggested_proxies: [{ proxy_code: '159001.SZ', proxy_name: '老ETF一', source: 'auto' }]
                        }
                    ],
                    proxy_splices: [
                        { fund_code: 'NEW1', proxy_code: '159001.SZ', proxy_name: '老ETF一', status: 'rejected_quality' }
                    ]
                }
            })
        };
    });

    renderApp();
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.home_start_setup_cta }));
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.goal_next_analyze_cta }));

    // Batch pre-check surfaces BOTH short-history funds BEFORE any /api/analyze call
    expect(await screen.findByText(/发现 2 只基金历史较短/)).toBeVisible();
    expect(calls.filter(c => c.url === '/api/analyze')).toHaveLength(0);

    // Uncheck NEW2, keep NEW1, apply in ONE analyze call
    const checkboxes = screen.getAllByRole('checkbox');
    expect(checkboxes).toHaveLength(2);
    fireEvent.click(checkboxes[1]);
    fireEvent.click(screen.getByRole('button', { name: /应用已选代理（1 只）并重新核对/ }));
    fireEvent.click(await screen.findByTestId('confirm-history'));

    await waitFor(() => expect(calls.filter(c => c.url === '/api/analyze')).toHaveLength(1));
    expect(calls.find(c => c.url === '/api/analyze').body.history_proxies).toEqual({
        NEW1: { proxy_code: '159001.SZ', source: 'auto' }
    });

    // Rejected proxy shows clear status note and does NOT re-prompt the apply button
    expect(await screen.findByText(/未通过历史重叠质量校验/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /应用已选代理/ })).not.toBeInTheDocument();
});

test('renders 3-block allocation cards, honest metrics, stress comfort highlight, continuous slider, pool notes, and legacy expander', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['EQ', 'BD', 'MM']));
    localStorage.setItem('fundNames', JSON.stringify({ EQ: '沪深300', BD: '国债ETF', MM: '货币基金' }));
    localStorage.setItem('fundAssetCategories', JSON.stringify({ EQ: 'equity', BD: 'bond', MM: 'money_market' }));

    const makePoint = (s, alpha, weights, categoryWeights, cagr, mdd, ciLow, ciHigh) => ({
        s,
        growth_share: alpha,
        weights,
        category_weights: categoryWeights,
        cagr,
        max_drawdown: mdd,
        worst_month: { month: '2022-04', portfolio_return: -0.025 * (alpha + 0.2) },
        annualized_mean: cagr + 0.005,
        mean_ci_low: ciLow,
        mean_ci_high: ciHigh,
        volatility: 0.02 + 0.14 * alpha,
        sharpe: 0.85,
        risk: 0.02 + 0.14 * alpha,
        return: cagr + 0.005,
        window_months: 60,
        window_start: '2021-01',
        window_end: '2025-12',
        growth_down_15: {
            shocks: { equity: -0.15, gold: -0.15, commodity: -0.15, other: -0.15 },
            portfolio_return_impact: -0.15 * alpha,
            loss_per_100k: 15000 * alpha
        },
        optimality_verified: true,
        max_kkt_residual: 1e-10,
        warnings: [],
        risk_audit: {
            status: 'ok',
            portfolio_annualized_volatility: 0.02 + 0.14 * alpha,
            category_contributions: [
                { category: 'bond', capital_weight: 1 - alpha, variance_contribution: 0.2, high_concentration: false },
                { category: 'equity', capital_weight: alpha, variance_contribution: 0.8, high_concentration: alpha >= 0.5 }
            ]
        }
    });

    const pCons = { ...makePoint(1.2, 0.2, { EQ: 0.2, BD: 0.8, MM: 0 }, { equity: 0.2, bond: 0.8 }, 0.042, 0.021, 0.012, 0.082), id: 'path_conservative' };
    const pBal = { ...makePoint(1.5, 0.5, { EQ: 0.5, BD: 0.5, MM: 0 }, { equity: 0.5, bond: 0.5 }, 0.064, 0.076, -0.01, 0.145), id: 'path_balanced' };
    const pGrow = { ...makePoint(1.8, 0.8, { EQ: 0.8, BD: 0.2, MM: 0 }, { equity: 0.8, bond: 0.2 }, 0.081, 0.132, null, null), id: 'path_growth' };
    const pLiq = makePoint(0.0, 0.0, { EQ: 0, BD: 0, MM: 1 }, { money_market: 1 }, 0.019, 0.0, 0.015, 0.023);

    vi.spyOn(global, 'fetch').mockImplementation(async url => ({
        ok: true,
        json: async () => (url === '/api/check_history' ? { history_window: { limiting_funds: [] } } : {
            efficient_frontier: [{ weights: { EQ: 0.1, BD: 0.2, MM: 0.7 }, risk: 0.02, return: 0.025 }],
            recommended_point_index: 0,
            target_candidates: {
                default_candidate_id: null,
                pool_regime: 'multi_asset_lbg',
                pool_notes: ['mmf_zero_on_bg_cards'],
                primary_candidate_ids: ['path_conservative', 'path_balanced', 'path_growth'],
                candidates: {
                    path_conservative: pCons,
                    path_balanced: pBal,
                    path_growth: pGrow
                },
                legacy_candidates: {
                    hierarchical_correlation: { ...pBal, id: 'hierarchical_correlation', legacy_limitation_code: 'legacy_vol_blind_flat_buckets' },
                    mvo_minimum_variance: { ...pLiq, id: 'mvo_minimum_variance', legacy_limitation_code: 'legacy_collapses_to_lowest_vol' },
                    erc_full_universe: { ...pLiq, id: 'erc_full_universe', legacy_limitation_code: 'legacy_unlevered_cash_collapse' },
                    erc_risky_only: { ...pCons, id: 'erc_risky_only', legacy_limitation_code: 'legacy_unlevered_bond_collapse' }
                },
                allocation_path: {
                    s_min: 0.0,
                    s_max: 2.0,
                    step: 0.05,
                    segments: ['L_to_B', 'B_to_G'],
                    blocks: { L: { codes: ['MM'] }, B: { codes: ['BD'] }, G: { codes: ['EQ'] } },
                    window_months: 60,
                    window_start: '2021-01',
                    window_end: '2025-12',
                    benchmark_rate: 0.018,
                    notes: ['mmf_zero_on_bg_cards'],
                    points: [pLiq, pCons, pBal, pGrow]
                }
            }
        })
    }));

    renderApp();
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.home_start_setup_cta }));
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));

    // Window disclaimer and all 3 cards render, with NO auto-opened preview and NO default badge!
    expect(await screen.findByTestId('goal-window-disclaimer')).toHaveTextContent('过去 60 个月历史统计（2021-01 至 2025-12），非未来收益预测');
    expect(screen.queryByRole('heading', { name: translations.zh.target_preview_title })).not.toBeInTheDocument();
    expect(screen.queryByTestId('goal-closest-badge')).not.toBeInTheDocument();
    expect(screen.queryByText(ledgerTranslations.zh.goal_candidate_recommended_badge)).not.toBeInTheDocument();

    // Card face metrics (CAGR, MDD, growth_down_15) & expandable Newey-West CI + ERC disclosures
    const balCard = screen.getByTestId('goal-card-path_balanced');
    expect(balCard).toHaveTextContent('6.40%');
    expect(balCard).toHaveTextContent('7.60%');
    expect(balCard).toHaveTextContent('¥7,500.00');
    const balDetails = balCard.querySelector('details');
    balDetails.open = true;
    expect(within(balDetails).getByText('-1.00% ~ 14.50%')).toBeVisible();
    expect(within(balDetails).getByText(ledgerTranslations.zh.goal_disclosure_flat_erc)).toBeVisible();
    expect(within(balDetails).getByText(ledgerTranslations.zh.goal_disclosure_erc_mv)).toBeVisible();

    // Null CI displays em-dash cleanly
    const growCard = screen.getByTestId('goal-card-path_growth');
    growCard.querySelector('details').open = true;
    expect(within(growCard.querySelector('details')).getByText('—')).toBeVisible();

    // Pool note explains MMF 0% on B-G cards and points to slider
    expect(screen.getByTestId('goal-pool-notes')).toHaveTextContent(ledgerTranslations.zh.pool_note_mmf_zero_on_bg_cards);

    // Optional stress comfort question highlights nearest primary card (¥7500 -> alphaHat=0.5 -> path_balanced)
    const stressInput = screen.getByLabelText(ledgerTranslations.zh.goal_stress_question_label);
    fireEvent.change(stressInput, { target: { value: '7500' } });
    await waitFor(() => expect(within(screen.getByTestId('goal-card-path_balanced')).getByTestId('goal-closest-badge')).toHaveTextContent(ledgerTranslations.zh.goal_candidate_closest_badge));
    fireEvent.change(stressInput, { target: { value: '2500' } });
    await waitFor(() => expect(within(screen.getByTestId('goal-card-path_conservative')).getByTestId('goal-closest-badge')).toBeVisible());
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.goal_stress_question_clear }));
    await waitFor(() => expect(screen.queryByTestId('goal-closest-badge')).not.toBeInTheDocument());

    // Continuous slider selects liquidity point (index 0 -> MM=100%) and opens TargetChangePreview
    const sliderSection = screen.getByTestId('allocation-path-slider');
    const rangeInput = within(sliderSection).getByRole('slider', { name: ledgerTranslations.zh.goal_slider_aria });
    fireEvent.change(rangeInput, { target: { value: '0' } });
    expect(sliderSection).toHaveTextContent('1.90%');
    fireEvent.click(within(sliderSection).getByRole('button', { name: ledgerTranslations.zh.goal_slider_select_cta }));
    const preview = screen.getByRole('region', { name: translations.zh.target_preview_title });
    expect(preview).toHaveTextContent('货币基金');
    expect(preview).toHaveTextContent('100.00%');

    // Legacy 4 candidates live inside collapsed Pro View with one-line limitation explanations
    const proView = screen.getByTestId('goal-pro-view');
    expect(proView).not.toHaveAttribute('open');
    proView.open = true;
    const legacySection = within(proView).getByTestId('legacy-research-candidates');
    expect(legacySection).toHaveTextContent(ledgerTranslations.zh.legacy_limit_legacy_vol_blind_flat_buckets);
    expect(legacySection).toHaveTextContent(ledgerTranslations.zh.legacy_limit_legacy_collapses_to_lowest_vol);
    expect(legacySection).toHaveTextContent(ledgerTranslations.zh.legacy_limit_legacy_unlevered_cash_collapse);
    expect(legacySection).toHaveTextContent(ledgerTranslations.zh.legacy_limit_legacy_unlevered_bond_collapse);
});

test('hides stress comfort question on defensive-only pools without growth assets', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['BD', 'MM']));
    localStorage.setItem('fundNames', JSON.stringify({ BD: '国债ETF', MM: '货币基金' }));
    localStorage.setItem('fundAssetCategories', JSON.stringify({ BD: 'bond', MM: 'money_market' }));

    vi.spyOn(global, 'fetch').mockImplementation(async url => ({
        ok: true,
        json: async () => (url === '/api/check_history' ? { history_window: { limiting_funds: [] } } : {
            efficient_frontier: [{ weights: { BD: 0.5, MM: 0.5 }, risk: 0.01, return: 0.025 }],
            recommended_point_index: 0,
            target_candidates: {
                default_candidate_id: null,
                pool_regime: 'defensive_lb',
                pool_notes: ['no_growth_assets'],
                primary_candidate_ids: ['path_liquidity', 'path_defensive_balanced', 'path_bond'],
                candidates: {
                    path_liquidity: { id: 'path_liquidity', s: 0, growth_share: 0, weights: { MM: 1, BD: 0 }, category_weights: { money_market: 1 }, cagr: 0.02, max_drawdown: 0 },
                    path_defensive_balanced: { id: 'path_defensive_balanced', s: 0.5, growth_share: 0, weights: { MM: 0.5, BD: 0.5 }, category_weights: { money_market: 0.5, bond: 0.5 }, cagr: 0.03, max_drawdown: 0.005 },
                    path_bond: { id: 'path_bond', s: 1, growth_share: 0, weights: { MM: 0, BD: 1 }, category_weights: { bond: 1 }, cagr: 0.04, max_drawdown: 0.01 }
                },
                allocation_path: {
                    s_min: 0,
                    s_max: 1,
                    step: 0.05,
                    segments: ['L_to_B'],
                    blocks: { L: { codes: ['MM'] }, B: { codes: ['BD'] }, G: { codes: [] } },
                    window_months: 36,
                    window_start: '2023-01',
                    window_end: '2025-12',
                    points: [
                        { s: 0, growth_share: 0, weights: { MM: 1, BD: 0 }, category_weights: { money_market: 1 }, cagr: 0.02, max_drawdown: 0 },
                        { s: 1, growth_share: 0, weights: { MM: 0, BD: 1 }, category_weights: { bond: 1 }, cagr: 0.04, max_drawdown: 0.01 }
                    ]
                }
            }
        })
    }));

    renderApp();
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.home_start_setup_cta }));
    fireEvent.click(screen.getByRole('button', { name: ledgerTranslations.zh.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));

    expect(await screen.findByTestId('goal-card-path_liquidity')).toBeVisible();
    expect(screen.queryByTestId('stress-comfort-question')).not.toBeInTheDocument();
    expect(screen.getByTestId('goal-pool-notes')).toHaveTextContent(ledgerTranslations.zh.pool_note_no_growth_assets);
});
