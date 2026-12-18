import { fireEvent, render, screen, within } from '@testing-library/react';
import App from './App';
import { LanguageProvider } from './LanguageContext';
import { ledgerTranslations } from './i18n/ledgerTranslations';
import { translations } from './i18n/translations';

vi.mock('echarts-for-react', () => ({ default: () => <div /> }));

const t = { ...translations.zh, ...ledgerTranslations.zh };
const button = name => screen.getByRole('button', { name });
const saved = () => JSON.parse(localStorage.getItem('confirmedTarget'));
const original = {
    id: 'path_growth', s: 1.8, growth_share: 0.8,
    weights: { EQ: 0.67, GOLD: 0.13, BD: 0.2 },
    risk_audit: { status: 'ok', portfolio_annualized_volatility: 0.12 },
    cagr: 0.10, max_drawdown: 0.09, window_start: '2021-01', window_end: '2025-12'
};

afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
});

test.each([
    ['statistics', { cagr: 0.1147, max_drawdown: 0.0988 }],
    ['window', { window_start: '2021-02', window_end: '2026-01' }],
    ['weights', { weights: { EQ: 0.65, GOLD: 0.15, BD: 0.2 } }]
])('reselect the growth card after reanalysis changes %s', async (_, changes) => {
    const next = { ...original, ...changes };
    localStorage.setItem('fundCodes', JSON.stringify(Object.keys(original.weights)));
    localStorage.setItem('fundAssetCategories', JSON.stringify({ EQ: 'equity', GOLD: 'gold', BD: 'bond' }));
    localStorage.setItem('confirmedTarget', JSON.stringify(original));
    vi.spyOn(global, 'fetch').mockImplementation(async url => ({
        ok: true,
        json: async () => url === '/api/check_history' ? { history_window: { limiting_funds: [] } } : {
            efficient_frontier: [], target_candidates: {
                primary_candidate_ids: ['path_growth'], candidates: { path_growth: next }
            }
        }
    }));
    render(<LanguageProvider><App /></LanguageProvider>);
    fireEvent.click(button(t.home_action_goal_cta));
    fireEvent.click(button(t.goal_next_analyze_cta));
    fireEvent.click(await screen.findByTestId('confirm-history'));
    const card = within(await screen.findByTestId('goal-card-path_growth'));
    const select = () => fireEvent.click(card.getByRole('button', { name: t.goal_candidate_select_cta }));
    expect(saved()).toEqual(original);
    select();
    const preview = screen.getByRole('region', { name: t.target_preview_title });
    if (changes.cagr) {
        expect(preview).toHaveTextContent('10.00%');
        expect(preview).toHaveTextContent('11.47%');
    }
    fireEvent.click(button(t.target_cancel_preview));
    expect(saved()).toEqual(original);
    select();
    fireEvent.click(button(t.target_confirm_switch));
    expect(saved()).toEqual(next);
    expect(card.getByRole('button', { name: t.goal_candidate_selected_cta })).toBeDisabled();
    fireEvent.click(button(t.target_undo));
    expect(saved()).toEqual(next);
    fireEvent.click(button(t.target_confirm_switch));
    expect(saved()).toEqual({ ...original, risk: null, return: null });
    expect(card.getByRole('button', { name: t.goal_candidate_select_cta })).toBeEnabled();
});
