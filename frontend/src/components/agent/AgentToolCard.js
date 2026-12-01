import React from 'react';
import { useLanguage } from '../../LanguageContext';

const moneyKeys = new Set(('monthly_budget monthly_budget_delta opening_cash current_cash cash_after cash_reserve_shortfall gross_buy gross_sell net_buy net_sale_proceeds buy_fee sell_fee transaction_fees buy_fees sell_fees opening_pending new_pending pending_after settled_sale_proceeds available_existing_cash minimum_cash_reserve target_cash unspent_amount opening_wealth_with_contribution projected_total_wealth current_holding target_holding executable_holding target_deviation target_deviations group_target_deviations fills fees').split(' '));
function DataView({value, t, field}) {
    if (value === null || value === undefined) return <span>{t('agent_unknown')}</span>;
    if (typeof value === 'number' && moneyKeys.has(field)) return <span>{value.toFixed(2)}</span>;
    if (typeof value !== 'object') {
        const key = 'agent_' + String(value);
        const translated = t(key);
        return <span>{translated === key ? String(value) : translated}</span>;
    }
    const entries = Object.entries(value);
    if (!entries.length) return <span>—</span>;
    return <dl className="agent-data">{entries.map(([key, child]) => {
        const translated = t('agent_' + key);
        return <React.Fragment key={key}><dt>{Array.isArray(value) ? (typeof child?.code === 'string' ? child.code : Number(key) + 1)
            : translated === 'agent_' + key ? key.replaceAll('_', ' ') : translated}</dt>
            <dd><DataView value={child} field={['fills','target_deviations','group_target_deviations'].includes(field) ? field : key} t={t} /></dd></React.Fragment>;
    })}</dl>;
}

const fields = ['gross_buy', 'net_buy', 'buy_fee', 'gross_sell', 'sell_fee', 'executable_holding', 'executable_weight', 'target_deviation'];
const totals = [['fees', 'transaction_fees'], ['cash', 'cash_after'], ['cash', 'cash_reserve_shortfall'], ['settlement', 'pending_after']];
function Simulation({data, t, language}) {
    const money = new Intl.NumberFormat(language, {style: 'currency', currency: 'CNY'});
    const ratio = new Intl.NumberFormat(language, {style: 'percent', maximumFractionDigits: 2});
    const render = (field, value) => !Number.isFinite(value) ? '—' : (field === 'executable_weight' ? ratio : money).format(value);
    const before = Object.fromEntries(data.baseline.rows.map(row => [row.code, row]));
    const after = Object.fromEntries(data.scenario.rows.map(row => [row.code, row]));
    const line = (code, key, first, last, diff) => <tr key={code + '/' + key}><th scope="row">{code}</th>
        <td>{t('agent_' + key)}</td>{[first, last, diff].map((value, i) => <td key={i}>{render(key, value)}</td>)}</tr>;
    return <><p>{t('agent_as_of')} · {data.as_of}</p><DataView value={data.assumptions} t={t} />
        {['baseline','scenario'].map((side, index) => data[side].fallback_used && <p key={side} className="agent-notice">
            {t(index ? 'agent_after' : 'agent_before')} · {t('agent_allocationFallback')} ({data[side].allocation_status})
        </p>)}
        <div className="agent-table-scroll" tabIndex={0}><table><thead><tr>
            {['asset', 'metric', 'before', 'after', 'delta'].map(key => <th key={key}>{t('agent_' + key)}</th>)}
        </tr></thead><tbody>
            {totals.map(([section, key]) => line(t('agent_account'), key, data.baseline[section][key], data.scenario[section][key], data.delta[key]))}
            {data.delta.rows.flatMap(row => fields.filter(key => key in (before[row.code] || {}) || key in (after[row.code] || {})).map(
                key => line(row.code, key, before[row.code]?.[key], after[row.code]?.[key], row[key])))}
            {Object.entries(data.delta.group_target_deviations || {}).map(([code, change]) => line(code, 'group_target_deviations',
                data.baseline.deviations.group_target_deviations?.[code], data.scenario.deviations.group_target_deviations?.[code], change))}
        </tbody></table></div><p>{t('agent_noRisk')}</p>
        <details><summary>{t('agent_constraints')}</summary><DataView value={{before: data.baseline.constraint_residuals,
            after: data.scenario.constraint_residuals, delta: data.delta.constraint_residuals}} t={t} /></details></>;
}
export default function AgentToolCard({card}) {
    const {language, t} = useLanguage();
    return <details className="agent-card" open={card.status === 'ok' && card.tool === 'simulate_what_if' ? true : undefined}>
        <summary>{t('agent_' + card.tool)}{!card.status && ' · ' + t('agent_running')}</summary>
        {card.error ? <p>{t('agent_unavailable')} · {card.error.code}</p>
            : card.data?.kind === 'simulation' ? <Simulation data={card.data} t={t} language={language} />
            : card.data && <DataView value={card.data} t={t} />}
    </details>;
}
