import React from 'react';
import { AlertCircle, CheckCircle2, ChevronRight, Loader2 } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';

const MONEY_KEYS = new Set('monthly_budget monthly_budget_delta opening_cash current_cash cash_after cash_reserve_shortfall gross_buy gross_sell net_buy net_sale_proceeds buy_fee sell_fee transaction_fees buy_fees sell_fees opening_pending new_pending pending_after settled_sale_proceeds available_existing_cash minimum_cash_reserve target_cash unspent_amount opening_wealth_with_contribution projected_total_wealth current_holding target_holding executable_holding target_deviation target_deviations group_target_deviations fills fees'.split(' '));
const SIM_FIELDS = ['gross_buy', 'net_buy', 'buy_fee', 'gross_sell', 'sell_fee', 'executable_holding', 'executable_weight', 'target_deviation'];
const SIM_TOTALS = [['fees', 'transaction_fees'], ['cash', 'cash_after'], ['cash', 'cash_reserve_shortfall'], ['settlement', 'pending_after']];

const trAgent = (t, key, fallback) => {
    const full = `agent_${key}`;
    const out = t(full);
    return out === full ? fallback : out;
};

function DataView({ value, t, field }) {
    if (value == null) return <span>{t('agent_unknown')}</span>;
    if (typeof value === 'number' && MONEY_KEYS.has(field)) return <span>{value.toFixed(2)}</span>;
    if (typeof value !== 'object') return <span>{trAgent(t, String(value), String(value))}</span>;
    const entries = Object.entries(value);
    if (!entries.length) return <span>—</span>;
    return (
        <dl className="agent-data">
            {entries.map(([key, child]) => (
                <React.Fragment key={key}>
                    <dt>{Array.isArray(value) ? (typeof child?.code === 'string' ? child.code : Number(key) + 1) : trAgent(t, key, key.replaceAll('_', ' '))}</dt>
                    <dd><DataView value={child} field={['fills', 'target_deviations', 'group_target_deviations'].includes(field) ? field : key} t={t} /></dd>
                </React.Fragment>
            ))}
        </dl>
    );
}

function Simulation({ data, t, language }) {
    const money = new Intl.NumberFormat(language, { style: 'currency', currency: 'CNY' });
    const ratio = new Intl.NumberFormat(language, { style: 'percent', maximumFractionDigits: 2 });
    const render = (field, value) => !Number.isFinite(value) ? '—' : (field === 'executable_weight' ? ratio : money).format(value);
    const before = Object.fromEntries(data.baseline.rows.map(r => [r.code, r]));
    const after = Object.fromEntries(data.scenario.rows.map(r => [r.code, r]));
    const line = (code, key, first, last, diff) => (
        <tr key={`${code}/${key}`}>
            <th scope="row">{code}</th>
            <td>{t(`agent_${key}`)}</td>
            {[first, last, diff].map((v, i) => <td key={i}>{render(key, v)}</td>)}
        </tr>
    );

    return (
        <>
            <p className="agent-sim-meta">{t('agent_as_of')} · {data.as_of}</p>
            <DataView value={data.assumptions} t={t} />
            {['baseline', 'scenario'].map((side, i) => data[side].fallback_used && (
                <p key={side} className="agent-notice">{t(i ? 'agent_after' : 'agent_before')} · {t('agent_allocationFallback')} ({data[side].allocation_status})</p>
            ))}
            <div className="agent-table-scroll" tabIndex={0}>
                <table>
                    <thead><tr>{['asset', 'metric', 'before', 'after', 'delta'].map(k => <th key={k}>{t(`agent_${k}`)}</th>)}</tr></thead>
                    <tbody>
                        {SIM_TOTALS.map(([sec, key]) => line(t('agent_account'), key, data.baseline[sec][key], data.scenario[sec][key], data.delta[key]))}
                        {data.delta.rows.flatMap(row => SIM_FIELDS.filter(k => k in (before[row.code] || {}) || k in (after[row.code] || {})).map(k => line(row.code, k, before[row.code]?.[k], after[row.code]?.[k], row[k])))}
                        {Object.entries(data.delta.group_target_deviations || {}).map(([code, diff]) => line(code, 'group_target_deviations', data.baseline.deviations.group_target_deviations?.[code], data.scenario.deviations.group_target_deviations?.[code], diff))}
                    </tbody>
                </table>
            </div>
            <p className="agent-sim-note">{t('agent_noRisk')}</p>
            <details className="agent-step-constraints">
                <summary>{t('agent_constraints')}</summary>
                <DataView value={{ before: data.baseline.constraint_residuals, after: data.scenario.constraint_residuals, delta: data.delta.constraint_residuals }} t={t} />
            </details>
        </>
    );
}

function stepMeta(card, t) {
    const d = card.data;
    if (!d || typeof d !== 'object') return null;
    if (typeof d.section === 'string') return trAgent(t, d.section, d.section);
    if (typeof d.scope === 'string') return trAgent(t, d.scope, d.scope);
    return typeof d.code === 'string' ? d.code : (typeof d.asset?.code === 'string' ? d.asset.code : null);
}

export function AgentToolSteps({ cards, turnStatus }) {
    const { language, t } = useLanguage();
    if (!cards?.length) return null;

    const unfinished = cards.find(c => !c.status);
    const active = turnStatus === 'running' && unfinished;
    const allFailed = cards.every(c => c.status === 'error' || c.status === 'unavailable');
    const uniqueLabels = [...new Set(cards.map(c => t(`agent_${c.tool}`)))];
    const preview = uniqueLabels.slice(0, 2).join(language === 'zh' ? '、' : ', ') + (uniqueLabels.length > 2 ? ' …' : '');

    const headline = active
        ? `${t('agent_stepsRunning').replace('{count}', String(cards.length))} · ${t(`agent_${active.tool}`)}`
        : (turnStatus === 'failed' || turnStatus === 'cancelled' || unfinished || allFailed)
            ? t('agent_stepsFailed').replace('{count}', String(cards.length))
            : cards.length === 1 ? t('agent_stepsDoneOne') : t('agent_stepsDone').replace('{count}', String(cards.length));

    return (
        <details className="agent-steps-group">
            <summary className="agent-steps-summary">
                <ChevronRight size={14} className="agent-steps-chevron" aria-hidden="true" />
                {active && <Loader2 size={13} className="agent-spin" aria-hidden="true" />}
                <span className="agent-steps-title">{headline}</span>
                {!active && <span className="agent-steps-preview">{preview}</span>}
            </summary>
            <div className="agent-steps-list">
                {cards.map(card => {
                    const meta = stepMeta(card, t);
                    const interrupted = !card.status && !active;
                    const st = interrupted ? 'error' : card.status;
                    return (
                        <details key={card.tool_id} className="agent-step-item">
                            <summary className="agent-step-summary">
                                <ChevronRight size={12} className="agent-step-chevron" aria-hidden="true" />
                                {!st ? <Loader2 size={13} className="agent-spin" aria-hidden="true" />
                                    : st === 'ok' ? <CheckCircle2 size={13} className="agent-step-ok" aria-hidden="true" />
                                        : <AlertCircle size={13} className="agent-step-err" aria-hidden="true" />}
                                <span className="agent-step-name">{t(`agent_${card.tool}`)}</span>
                                {meta && <span className="agent-step-tag">{meta}</span>}
                                {!card.status && <span className="agent-step-state">{t(interrupted ? 'agent_interrupted' : 'agent_running')}</span>}
                            </summary>
                            <div className="agent-step-body">
                                {interrupted ? t('agent_interrupted')
                                    : card.error ? <p className="agent-step-error">{t('agent_unavailable')} · {card.error.code}</p>
                                        : card.data?.kind === 'simulation' ? <Simulation data={card.data} t={t} language={language} />
                                            : card.data ? <DataView value={card.data} t={t} /> : null}
                            </div>
                        </details>
                    );
                })}
            </div>
        </details>
    );
}
