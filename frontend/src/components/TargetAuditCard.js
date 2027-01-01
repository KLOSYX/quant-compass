import React from 'react';
import { useLanguage } from '../LanguageContext';
import { categoryLabel, formatPercentValue, formatRatio } from '../portfolioViewUtils';

function ContributionTable({ rows, byAsset, t }) {
    if (!rows?.length) return null;
    return (
        <div className="audit-table-wrap">
            <table className="data-table">
                <caption>{t(byAsset ? 'audit_assets' : 'audit_categories')}</caption>
                <thead><tr>
                    <th scope="col">{t(byAsset ? 'target_asset' : 'header_asset_category')}</th>
                    <th scope="col">{t('audit_capital')}</th><th scope="col">{t('audit_variance')}</th>
                </tr></thead>
                <tbody>{rows.map(row => (
                    <tr key={byAsset ? row.code : row.category}>
                        <th scope="row">
                            {byAsset ? (row.name || row.code) : categoryLabel(row.category, t)}
                            {byAsset && row.name && row.name !== row.code && <small>{row.code}</small>}
                        </th>
                        <td>{formatPercentValue(row.capital_weight)}</td>
                        <td className={row.high_concentration ? 'audit-concentration' : undefined}>
                            {formatPercentValue(row.variance_contribution)}
                            {row.high_concentration && <small>{t('audit_high_concentration')}</small>}
                        </td>
                    </tr>
                ))}</tbody>
            </table>
        </div>
    );
}

function ScenarioTables({ audit, t }) {
    const categoryValues = values => Object.entries(values || {}).map(([cat, val]) => `${categoryLabel(cat, t)} ${formatPercentValue(val)}`).join(' · ') || '—';
    return (
        <div className="audit-scenarios">
            <div className="audit-table-wrap"><table className="data-table">
                <caption>{t('audit_worst_months')}</caption>
                <thead><tr><th>{t('audit_month')}</th><th>{t('audit_month_return')}</th><th>{t('audit_category_impact')}</th></tr></thead>
                <tbody>
                    {audit.worst_historical_months?.map(m => (
                        <tr key={m.month}><th scope="row">{m.month}</th><td>{formatPercentValue(m.portfolio_return)}</td><td>{categoryValues(m.category_impacts)}</td></tr>
                    ))}
                    {!audit.worst_historical_months?.length && <tr><td colSpan="3">{t('data_insufficient')}</td></tr>}
                </tbody>
            </table></div>
            <div className="audit-table-wrap"><table className="data-table">
                <caption>{t('audit_stress')}</caption>
                <thead><tr><th>{t('audit_scenario')}</th><th>{t('audit_impact')}</th><th>{t('audit_loss_100k')}</th></tr></thead>
                <tbody>
                    {audit.deterministic_stress_scenarios?.map(s => (
                        <tr key={s.id}><th scope="row">{t(`stress_${s.id}`)}</th><td>{formatPercentValue(s.portfolio_return_impact)}</td><td>{formatRatio(s.loss_per_100k)}</td></tr>
                    ))}
                    {!audit.deterministic_stress_scenarios?.length && <tr><td colSpan="3">{t('data_insufficient')}</td></tr>}
                </tbody>
            </table></div>
        </div>
    );
}

export default function TargetAuditCard({ candidates, point, duplicateWarnings = [], substitutes = {}, onInspect, onSubstituteChange }) {
    const { t } = useLanguage();
    const audit = point?.risk_audit;
    if (!candidates && !audit && !duplicateWarnings?.length) return null;
    return (
        <section className="target-audit" aria-labelledby="target-audit-heading">
            <h4 id="target-audit-heading">{t('audit_title')}</h4>
            {duplicateWarnings?.map(({ code_a, code_b, name_a, name_b, correlation }) => {
                const allowed = !substitutes[code_a] && !substitutes[code_b] && !Object.values(substitutes).includes(code_b);
                return (
                    <div key={`${code_a}-${code_b}`} className="recommendation-diagnostic diagnostic-warning">
                        <strong>{t('audit_duplicates')}</strong>
                        <p>{name_a || code_a} / {name_b || code_b} · {t('audit_correlation')} {formatRatio(correlation, 4)}</p>
                        <button type="button" className="text-link-btn" disabled={!allowed} onClick={() => onSubstituteChange(code_b, code_a)}>
                            {t('audit_link_substitute').replace('{primary}', code_a).replace('{substitute}', code_b)}
                        </button>
                        {!allowed && <p>{t('audit_relationship_conflict')}</p>}
                    </div>
                );
            })}
            {candidates && (
                <div className="candidate-options" role="group" aria-label={t('audit_candidates')}>
                    {Object.entries(candidates).map(([id, cand]) => (
                        <button type="button" className="btn" key={id} aria-pressed={cand === point} disabled={!cand} onClick={() => onInspect(cand)}>
                            {t(`candidate_${id}`)}{cand && !Object.keys(cand.weights || {}).length && ` · ${t('candidate_unavailable')}`}
                        </button>
                    ))}
                </div>
            )}
            {point && (
                <p className="panel-copy">
                    {point.id ? t(`candidate_${point.id}`) : (Number.isFinite(point.s) ? t('goal_slider_heading') : t(point.target_source === 'manual' ? 'manual_target_editor' : 'frontier_fixed_statistics'))}
                </p>
            )}
            {point?.legacy_limitation_code && <p className="panel-copy">{t(`legacy_limit_${point.legacy_limitation_code}`)}</p>}
            {point?.warnings?.map(reason => <p className="metric-warning" key={reason}>{t(`candidate_warning_${reason}`)}</p>)}
            {Number.isFinite(point?.max_kkt_residual) && <p className="panel-copy">{t('candidate_kkt_residual')} {point.max_kkt_residual.toExponential(2)}</p>}
            {audit?.status !== 'ok' && <p>{t('audit_unavailable')}</p>}
            {audit && <>
                <p>{t('audit_volatility')} <strong>{formatPercentValue(audit.portfolio_annualized_volatility)}</strong></p>
                <ContributionTable rows={audit.asset_contributions} byAsset t={t} />
                <ContributionTable rows={audit.category_contributions} t={t} />
                <ScenarioTables audit={audit} t={t} />
            </>}
        </section>
    );
}
