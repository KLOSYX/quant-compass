import { policyNotes } from './monthlyPolicy';
import { buildExecutionPayload } from './hooks/workbenchHelpers';

test('a higher priority hold does not silence carryover warnings', () => {
    const plan = { policy_version: 's1-3.4', carry_confirmed: false,
        risk_sale_analysis: { status: 'disabled' }, carry_warning: 'carry_unconfirmed' };
    expect(policyNotes(plan, 'zh').join(' ')).toContain('核对');
    expect(policyNotes(plan, 'en').join(' ')).toContain('carryover');
    expect(policyNotes({}, 'zh')).toEqual([]);
});

test('new split does not reuse or duplicate legacy proceeds', () => {
    const payload = buildExecutionPayload({ splitPending: true, carryCash: '20', carryConfirmed: false,
        pendingProceeds: '120', pendingReserve: '80', availableCash: '' }, true);
    expect(payload).toMatchObject({ pending_investment_proceeds: 120, pending_reserve_proceeds: 80,
        carry_cash: 20, carry_confirmed: false, available_existing_cash: 0 });
    expect(payload).not.toHaveProperty('pending_sale_proceeds');
});

test('the bilingual study remains outside executable orders', () => {
    const plan = { policy_version: 's1-3.4', carry_confirmed: true, sale_decisions: [],
        return_adjustment_advisory: { status: 'research_only', code: 'A', gross_sell: 29000,
            windows: 25, mean_gain: 3356.31, lower_bound: 3351.48, simulated_fees: 0, simulated_buys: { B: 29000 } } };
    expect(policyNotes(plan, 'zh').join(' ')).toContain('不计入本月卖单');
    expect(policyNotes(plan, 'en').join(' ')).toContain('excluded');
    expect(policyNotes(plan, 'en').join(' ')).toContain('3,351.48');
    expect(plan.sale_decisions).toEqual([]);
});
