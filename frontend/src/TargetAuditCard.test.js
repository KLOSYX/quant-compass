import { fireEvent, render, screen, within } from '@testing-library/react';
import PortfolioOptimizer from './PortfolioOptimizer';
import { LanguageProvider } from './LanguageContext';
import { strategyTranslations } from './i18n/strategyTranslations';
import { translations } from './i18n/translations';
import { ledgerTranslations } from './i18n/ledgerTranslations';

vi.mock('echarts-for-react', () => ({ default: ({ onEvents }) =>
    <button onClick={() => onEvents.click({ seriesIndex: 0, dataIndex: 0 })}>Frontier point</button> }));

const scenarioIds = ['equity_down_15', 'gold_down_15', 'equity_gold_down_15', 'growth_down_15'];
const audit = {
    status: 'ok', portfolio_annualized_volatility: 0.096,
    asset_contributions: [{ code: 'A', name: 'Fund A', capital_weight: 0.4, variance_contribution: 0.73, high_concentration: true }],
    category_contributions: [{ category: 'liquidity', capital_weight: 0.6, variance_contribution: 0.27, high_concentration: false }],
    worst_historical_months: [{ month: '2020-03', portfolio_return: -0.043, category_impacts: { equity: -0.031 } }],
    deterministic_stress_scenarios: scenarioIds.map((id, index) => ({
        id, portfolio_return_impact: [-0.03, -0.02, -0.05, -0.06][index], loss_per_100k: [3000, 2000, 5000, 6000][index]
    }))
};

test('strategy locales contain matching keys and nonempty translations', () => {
    expect(Object.keys(strategyTranslations.zh).sort()).toEqual(Object.keys(strategyTranslations.en).sort());
    Object.values(strategyTranslations).forEach(locale => {
        Object.values(locale).forEach(value => expect(value.trim()).not.toBe(''));
    });
});

test.each(['zh', 'en'])('previews and audits primary + legacy candidates with null default, then links duplicates without silently changing the target (%s)', async language => {
    localStorage.clear();
    const t = { ...translations[language], ...strategyTranslations[language], ...ledgerTranslations[language] };
    localStorage.setItem('appLanguage', language);
    localStorage.setItem('fundCodes', JSON.stringify(['A', 'B']));
    localStorage.setItem('fundNames', JSON.stringify({ A: 'Fund A', B: 'Fund B' }));
    const balanced = { id: 'path_balanced', s: 1.5, growth_share: 0.5, weights: { A: 0.4, B: 0.6 }, risk_audit: audit };
    const hierarchical = { id: 'hierarchical_correlation', weights: { A: 0.4, B: 0.6 }, legacy_limitation_code: 'legacy_vol_blind_flat_buckets', risk_audit: audit };
    const mvo = { id: 'mvo_minimum_variance', weights: { A: 1 }, legacy_limitation_code: 'legacy_collapses_to_lowest_vol', risk_audit: {
        status: 'unavailable', asset_contributions: [{ code: 'A', capital_weight: 1, variance_contribution: null }]
    } };
    const analysis = {
        efficient_frontier: [{ weights: mvo.weights, risk: 0.1, return: 0.04,
            risk_audit: { ...audit, portfolio_annualized_volatility: 0.119 } }], recommended_point_index: 0,
        target_candidates: {
            default_candidate_id: null,
            primary_candidate_ids: ['path_balanced'],
            candidates: { path_balanced: balanced },
            legacy_candidates: {
                hierarchical_correlation: hierarchical,
                mvo_minimum_variance: mvo,
                erc_full_universe: { ...hierarchical, id: 'erc_full_universe', legacy_limitation_code: 'legacy_unlevered_cash_collapse' },
                erc_risky_only: { id: 'erc_risky_only', weights: {}, warnings: ['empty_risky_universe'], legacy_limitation_code: 'legacy_unlevered_bond_collapse' }
            }
        },
        duplicate_exposure_warnings: [{ code_a: 'A', code_b: 'B', name_a: 'Fund A', name_b: 'Fund B', correlation: 0.991 }]
    };
    const fetchMock = vi.spyOn(global, 'fetch').mockResolvedValue({ ok: true, json: async () => analysis });
    render(<LanguageProvider><PortfolioOptimizer /></LanguageProvider>);
    fireEvent.click(screen.getByRole('button', { name: t.home_start_setup_cta }));
    fireEvent.click(screen.getByRole('button', { name: t.goal_next_analyze_cta }));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    const proView = await screen.findByTestId('goal-pro-view');
    proView.open = true;
    const card = within(screen.getByRole('region', { name: t.audit_title }));
    expect(localStorage.getItem('confirmedTarget')).toBeNull();
    // default_candidate_id=null must NOT auto-open TargetChangePreview
    expect(screen.queryByRole('region', { name: t.target_preview_title })).not.toBeInTheDocument();
    expect(card.getByRole('button', { name: t.candidate_path_balanced })).toHaveAttribute('aria-pressed', 'true');
    expect(card.getByRole('button', { name: t.candidate_erc_full_universe })).toBeEnabled();
    const asset = within(card.getByRole('table', { name: t.audit_assets }));
    expect(asset.getByRole('row', { name: /Fund A/ })).toHaveTextContent('40.00%73.00%');
    expect(asset.getByText(t.audit_high_concentration).closest('td')).toHaveClass('audit-concentration');
    expect(card.getByRole('table', { name: t.audit_categories })).toHaveTextContent(t.asset_category_liquidity);
    expect(card.getByRole('table', { name: t.audit_worst_months })).toHaveTextContent('2020-03-4.30%');
    scenarioIds.forEach(id => expect(card.getByText(t[`stress_${id}`])).toBeVisible());
    expect(card.getByRole('row', { name: new RegExp(t.stress_growth_down_15) })).toHaveTextContent('-6.00%6000.00');
    fireEvent.click(card.getByRole('button', { name: t.candidate_mvo_minimum_variance }));
    expect(card.getByText(t.audit_unavailable)).toBeVisible();
    expect(card.getByText(t.legacy_limit_legacy_collapses_to_lowest_vol)).toBeVisible();
    expect(card.getByRole('table', { name: t.audit_assets })).toHaveTextContent('100.00%--');
    fireEvent.click(card.getByRole('button', { name: `${t.candidate_erc_risky_only} · ${t.candidate_unavailable}` }));
    expect(card.getByText(t.candidate_warning_empty_risky_universe)).toBeVisible();
    expect(screen.queryByRole('button', { name: t.target_confirm_switch })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Frontier point' }));
    expect(card.getByText('11.90%')).toBeVisible();
    fireEvent.click(card.getByRole('button', { name: t.candidate_path_balanced }));
    expect(within(screen.getByRole('region', { name: t.target_preview_title })).getByText('40.00%')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: t.target_confirm_switch }));
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(balanced.weights);
    fireEvent.click(card.getByRole('button', { name: t.audit_link_substitute.replace('{primary}', 'A').replace('{substitute}', 'B') }));
    expect(JSON.parse(localStorage.getItem('fundSubstituteFor'))).toEqual({ B: 'A' });
    expect(JSON.parse(localStorage.getItem('confirmedTarget')).weights).toEqual(balanced.weights);
    expect(screen.getByRole('alert')).toHaveTextContent(t.target_positive_substitute.replace('{code}', 'B').replace('{primary}', 'A'));
    expect(screen.queryByLabelText(t.monthly_budget)).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: t.audit_title })).not.toBeInTheDocument();
    const refreshedPro = await screen.findByTestId('goal-pro-view');
    refreshedPro.open = true;
    expect(screen.getByRole('region', { name: t.audit_title })).toBeVisible();
    expect(JSON.parse(fetchMock.mock.calls.at(-1)[1].body).substitute_for).toEqual({ B: 'A' });
});

afterEach(() => vi.restoreAllMocks());
