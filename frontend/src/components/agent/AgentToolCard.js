import React from 'react';
import { AlertCircle, CheckCircle2, ChevronRight, Loader2 } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';

const moneyKeys = new Set(('monthly_budget monthly_budget_delta opening_cash current_cash cash_after cash_reserve_shortfall gross_buy gross_sell net_buy net_sale_proceeds buy_fee sell_fee transaction_fees buy_fees sell_fees opening_pending new_pending pending_after settled_sale_proceeds available_existing_cash minimum_cash_reserve target_cash unspent_amount opening_wealth_with_contribution projected_total_wealth current_holding target_holding executable_holding target_deviation target_deviations group_target_deviations fills fees').split(' '));
function DataView({ value, t, field }) {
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
            <dd><DataView value={child} field={['fills', 'target_deviations', 'group_target_deviations'].includes(field) ? field : key} t={t} /></dd></React.Fragment>;
    })}</dl>;
}

const fields = ['gross_buy', 'net_buy', 'buy_fee', 'gross_sell', 'sell_fee', 'executable_holding', 'executable_weight', 'target_deviation'];
const totals = [['fees', 'transaction_fees'], ['cash', 'cash_after'], ['cash', 'cash_reserve_shortfall'], ['settlement', 'pending_after']];
function Simulation({ data, t, language }) {
    const money = new Intl.NumberFormat(language, { style: 'currency', currency: 'CNY' });
    const ratio = new Intl.NumberFormat(language, { style: 'percent', maximumFractionDigits: 2 });
    const render = (field, value) => !Number.isFinite(value) ? '—' : (field === 'executable_weight' ? ratio : money).format(value);
    const before = Object.fromEntries(data.baseline.rows.map(row => [row.code, row]));
    const after = Object.fromEntries(data.scenario.rows.map(row => [row.code, row]));
    const line = (code, key, first, last, diff) => <tr key={code + '/' + key}><th scope="row">{code}</th>
        <td>{t('agent_' + key)}</td>{[first, last, diff].map((value, i) => <td key={i}>{render(key, value)}</td>)}</tr>;
    return <><p className="agent-sim-meta">{t('agent_as_of')} · {data.as_of}</p><DataView value={data.assumptions} t={t} />
        {['baseline', 'scenario'].map((side, index) => data[side].fallback_used && <p key={side} className="agent-notice">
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
        </tbody></table></div><p className="agent-sim-note">{t('agent_noRisk')}</p>
        <details className="agent-step-constraints"><summary>{t('agent_constraints')}</summary><DataView value={{
            before: data.baseline.constraint_residuals,
            after: data.scenario.constraint_residuals,
            delta: data.delta.constraint_residuals
        }} t={t} /></details></>;
}

function PythonAnalysis({ data, t }) {
    const metaParts = [];
    if (data.as_of) metaParts.push(`${t('agent_as_of')} · ${data.as_of}`);
    if (typeof data.elapsed_ms === 'number') metaParts.push(`${data.elapsed_ms} ms`);
    if (Array.isArray(data.packages_used) && data.packages_used.length) {
        metaParts.push(data.packages_used.join(', '));
    }
    return <>
        {data.purpose && <p className="agent-py-purpose">{data.purpose}</p>}
        {metaParts.length > 0 && <p className="agent-sim-meta">{metaParts.join(' · ')}</p>}
        {data.has_result && data.result !== null && data.result !== undefined && (
            <div className="agent-py-section">
                <strong className="agent-py-label">{t('agent_py_result')}</strong>
                <DataView value={data.result} t={t} />
            </div>
        )}
        {data.stdout && (
            <div className="agent-py-section">
                <strong className="agent-py-label">{t('agent_py_stdout')}</strong>
                <pre className="agent-py-pre">{data.stdout}</pre>
                {data.stdout_truncated && <p className="agent-sim-note">{t('agent_py_truncated')}</p>}
            </div>
        )}
        {data.non_finite_sanitized && <p className="agent-sim-note">{t('agent_py_non_finite')}</p>}
        {data.code && (
            <details className="agent-step-constraints">
                <summary>{t('agent_py_code')}</summary>
                <pre className="agent-py-code">{data.code}</pre>
            </details>
        )}
    </>;
}

function stepMeta(card, t) {
    const data = card.data;
    if (!data || typeof data !== 'object') return null;
    if (data.kind === 'python_analysis') {
        if (typeof data.purpose === 'string' && data.purpose.trim()) {
            const text = data.purpose.trim();
            return text.length > 36 ? text.slice(0, 35) + '…' : text;
        }
        return typeof data.elapsed_ms === 'number' ? `${data.elapsed_ms} ms` : null;
    }
    if (typeof data.section === 'string') {
        const key = 'agent_' + data.section;
        const translated = t(key);
        return translated === key ? data.section : translated;
    }
    if (typeof data.scope === 'string') {
        const key = 'agent_' + data.scope;
        const translated = t(key);
        return translated === key ? data.scope : translated;
    }
    if (typeof data.code === 'string') return data.code;
    if (typeof data.asset?.code === 'string') return data.asset.code;
    return null;
}

function StepStatusIcon({ status }) {
    if (!status) return <Loader2 size={13} className="agent-spin" aria-hidden="true" />;
    if (status === 'ok') return <CheckCircle2 size={13} className="agent-step-ok" aria-hidden="true" />;
    return <AlertCircle size={13} className="agent-step-err" aria-hidden="true" />;
}

function ToolCardContent({ card, t, language }) {
    if (card.error) return <p className="agent-step-error">{t('agent_unavailable')} · {card.error.code}</p>;
    if (card.data?.kind === 'simulation') return <Simulation data={card.data} t={t} language={language} />;
    if (card.data?.kind === 'python_analysis') return <PythonAnalysis data={card.data} t={t} />;
    return card.data ? <DataView value={card.data} t={t} /> : null;
}

export function AgentToolSteps({ cards, turnStatus }) {
    const { language, t } = useLanguage();
    if (!cards || cards.length === 0) return null;

    const active = cards.find(card => !card.status);
    const allFailed = cards.every(card => card.status === 'error' || card.status === 'unavailable');
    const uniqueLabels = [];
    for (const card of cards) {
        const label = t('agent_' + card.tool);
        if (!uniqueLabels.includes(label)) uniqueLabels.push(label);
    }
    const preview = uniqueLabels.slice(0, 2).join(language === 'zh' ? '、' : ', ') + (uniqueLabels.length > 2 ? ' …' : '');

    let headline;
    if (active) {
        headline = `${t('agent_stepsRunning').replace('{count}', String(cards.length))} · ${t('agent_' + active.tool)}`;
    } else if (turnStatus === 'failed' || turnStatus === 'cancelled' || allFailed) {
        headline = t('agent_stepsFailed').replace('{count}', String(cards.length));
    } else if (cards.length === 1) {
        headline = t('agent_stepsDoneOne');
    } else {
        headline = t('agent_stepsDone').replace('{count}', String(cards.length));
    }

    return (
        <details className="agent-steps-group">
            <summary className="agent-steps-summary">
                <ChevronRight size={14} className="agent-steps-chevron" aria-hidden="true" />
                {active ? <Loader2 size={13} className="agent-spin" aria-hidden="true" /> : null}
                <span className="agent-steps-title">{headline}</span>
                {!active && <span className="agent-steps-preview">{preview}</span>}
            </summary>
            <div className="agent-steps-list">
                {cards.map(card => {
                    const meta = stepMeta(card, t);
                    return (
                        <details key={card.tool_id} className="agent-step-item">
                            <summary className="agent-step-summary">
                                <ChevronRight size={12} className="agent-step-chevron" aria-hidden="true" />
                                <StepStatusIcon status={card.status} />
                                <span className="agent-step-name">{t('agent_' + card.tool)}</span>
                                {meta && <span className="agent-step-tag">{meta}</span>}
                                {!card.status && <span className="agent-step-state">{t('agent_running')}</span>}
                            </summary>
                            <div className="agent-step-body">
                                <ToolCardContent card={card} t={t} language={language} />
                            </div>
                        </details>
                    );
                })}
            </div>
        </details>
    );
}

export default function AgentToolCard({ card }) {
    const { language, t } = useLanguage();
    const meta = stepMeta(card, t);
    const openByDefault = card.status === 'ok' && card.tool === 'simulate_what_if';
    return (
        <details className="agent-card" open={openByDefault ? true : undefined}>
            <summary className="agent-card-summary">
                <ChevronRight size={14} className="agent-steps-chevron" aria-hidden="true" />
                <StepStatusIcon status={card.status} />
                <span className="agent-card-title">{t('agent_' + card.tool)}</span>
                {meta && <span className="agent-step-tag">{meta}</span>}
                {!card.status && <span className="agent-step-state">{t('agent_running')}</span>}
            </summary>
            <div className="agent-card-body">
                <ToolCardContent card={card} t={t} language={language} />
            </div>
        </details>
    );
}
