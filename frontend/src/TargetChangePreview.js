import React, { useEffect, useRef } from 'react';
import { useLanguage } from './LanguageContext';
import { formatPercentValue } from './portfolioViewUtils';

export function sameTargetWeights(left, right) {
    if (!left?.weights || !right?.weights) return false;
    const codes = new Set([...Object.keys(left.weights), ...Object.keys(right.weights)]);
    return [...codes].every(code => Math.abs((left.weights[code] || 0) - (right.weights[code] || 0)) < 1e-8);
}

function sameData(a, b) {
    if (a === b) return true;
    if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
    const keys = Object.keys(a);
    return keys.length === Object.keys(b).length &&
        keys.every(key => Object.hasOwn(b, key) && sameData(a[key], b[key]));
}

// Path cards and slider points share the metrics but only cards carry labels.
// Reanalysis clears the chart aliases risk/return, not volatility/annualized_mean.
function pathData({ id, method, macro_bucket_map, risk, return: expectedReturn, ...data }) {
    return data;
}

export const isPathTarget = point => Boolean(point && (
    'cagr' in point || 'growth_share' in point || String(point.id).startsWith('path_')
));

export function sameTargetSnapshot(left, right) {
    if (!sameTargetWeights(left, right)) return false;
    if (!isPathTarget(left) && !isPathTarget(right)) {
        return true;
    }
    return sameData(pathData(left), pathData(right));
}

function UpdatedStatistics({ current, candidate }) {
    const { t } = useLanguage();
    const period = point => [point.window_start, point.window_end].filter(Boolean).join(' – ') || '—';
    const metrics = [
        ['target_sample_window', period],
        ['goal_metric_cagr', point => formatPercentValue(point.cagr)],
        ['goal_metric_mdd', point => formatPercentValue(point.max_drawdown)],
    ];
    return <>
        <p className="target-change-summary">{t('target_same_allocation')}</p>
        {metrics.map(([key, format]) => format(current) !== format(candidate) && (
            <p key={key}>{t(key)} · {format(current)} → {format(candidate)}</p>
        ))}
    </>;
}

export default function TargetChangePreview({ current, candidate, fundNames, busy, onConfirm, onCancel }) {
    const { t } = useLanguage();
    const heading = useRef(null);
    useEffect(() => { heading.current?.focus(); }, [candidate]);
    const rows = [...new Set([...Object.keys(current?.weights || {}), ...Object.keys(candidate.weights)])].map(code => ({
        code, before: current?.weights?.[code] || 0, after: candidate.weights[code] || 0
    })).sort((a, b) => Math.abs(b.after - b.before) - Math.abs(a.after - a.before));
    const maxChange = Math.max(0, ...rows.map(row => Math.abs(row.after - row.before))) * 100;
    return (
        <section className="target-change-preview" aria-labelledby="target-preview-title">
            <h4 id="target-preview-title" ref={heading} tabIndex={-1}>{t('target_preview_title')}</h4>
            <p>{t(current ? 'target_preview_explanation' : 'target_initial_explanation')}</p>
            {current && maxChange === 0 && <UpdatedStatistics current={current} candidate={candidate} />}
            {current && maxChange > 0 && <p className="target-change-summary">{t('target_max_change').replace('{value}', maxChange.toFixed(2))}</p>}
            <div className="target-change-table-wrap">
                <table>
                    <thead><tr><th>{t('target_asset')}</th><th>{t('target_current')}</th><th>{t('target_candidate')}</th><th>{t('target_difference')}</th></tr></thead>
                    <tbody>{rows.map(({ code, before, after }) => (
                        <tr key={code}><th scope="row">{fundNames[code] || code}<small>{code}</small></th>
                            <td>{current ? `${(before * 100).toFixed(2)}%` : '—'}</td><td>{(after * 100).toFixed(2)}%</td>
                            <td>{current ? (
                                <span className={`target-difference ${after > before ? 'increase' : after < before ? 'decrease' : ''}`}>
                                    {after > before ? '+' : ''}{((after - before) * 100).toFixed(2)}
                                </span>
                            ) : '—'}</td>
                        </tr>
                    ))}</tbody>
                </table>
            </div>
            <p>{t('target_switch_warning')}</p>
            <div className="inline-actions">
                <button type="button" className="btn btn-primary" disabled={busy} onClick={onConfirm}>{t('target_confirm_switch')}</button>
                <button type="button" className="text-link-btn" onClick={onCancel}>{t('target_cancel_preview')}</button>
            </div>
        </section>
    );
}
