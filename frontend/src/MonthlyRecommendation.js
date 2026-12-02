import React from 'react';
import { AlertTriangle, ClipboardCheck, Download } from 'lucide-react';
import { useLanguage } from './LanguageContext';
import { localizedAdviceReason } from './i18n/strategyTranslations';
import { ASSET_CATEGORY_OPTIONS, formatPercentValue, getAllocationSignalLabel, getAdviceActionMeta } from './portfolioViewUtils';

const money = value => Number.isFinite(value) ? `¥${value.toFixed(2)}` : '—';
const percent = (value, digits = 2) => Number.isFinite(value) ? formatPercentValue(value, digits) : '—';
const exposureStates = [
    ['current_category_exposures', 'workbench_exposure_current', 'current'],
    ['projected_category_exposures', 'workbench_exposure_projected', 'projected'],
    ['target_category_exposures', 'workbench_exposure_target', 'target']
];
const accountCodes = ['Cash', 'PendingCash', 'RiskFree'];

function CategoryExposure({ result, t }) {
    const categories = new Set(exposureStates.flatMap(([field]) => Object.keys(result[field] || {})));
    if (categories.size === 0) return null;

    return (
        <section className="category-exposure" aria-labelledby="category-exposure-heading">
            <h4 id="category-exposure-heading">{t('workbench_category_exposure')}</h4>
            <table className="exposure-table">
                <thead>
                    <tr>
                        <th scope="col">{t('header_asset_category')}</th>
                        {exposureStates.map(([, label]) => <th scope="col" key={label}>{t(label)}</th>)}
                    </tr>
                </thead>
                <tbody>
                    {[...categories].map(category => (
                        <tr key={category}>
                            <th scope="row">{t(ASSET_CATEGORY_OPTIONS.includes(category) ? `asset_category_${category}` : 'asset_category_other')}</th>
                            {exposureStates.map(([field, , phase]) => {
                                const value = result[field]?.[category];
                                return (
                                    <td key={field} className={`exposure-${phase}`}>
                                        <span className="exposure-value">{percent(value)}</span>
                                        <span className="exposure-track" aria-hidden="true">
                                            {Number.isFinite(value) && <span style={{ width: formatPercentValue(value, 6) }} />}
                                        </span>
                                    </td>
                                );
                            })}
                        </tr>
                    ))}
                </tbody>
            </table>
        </section>
    );
}

function DecisionNotes({ result, t }) {
    const { cash_reserve_shortfall: shortfall, optimizer_info: risk, rebalancing, execution_allocation: execution } = result;
    const riskWarning = risk?.cvar_preference_exceeded || risk?.drawdown_preference_exceeded;
    const readiness = result.decision_readiness === 'manual_review_required' ? 'decision_manual_review_required' : 'decision_research_only';
    return (
        <div className="decision-notes">
            {(shortfall > 0 || riskWarning) && (
                <div className="decision-alert">
                    <AlertTriangle size={18} aria-hidden="true" />
                    <div>
                        {shortfall > 0 && <p><strong>{t('cash_reserve_shortfall')}: {money(shortfall)}</strong></p>}
                        {riskWarning && <p>{t('risk_preference_exceeded_warning')}</p>}
                    </div>
                </div>
            )}
            <div className="recommendation-diagnostic">
                <h4 className="diagnostic-title">{t('decision_readiness')}</h4>
                <p className="diagnostic-copy">{t(readiness)}</p>
                {result.target_reached === false && (
                    <p className="diagnostic-copy">{t(result.group_target_reached ? 'group_target_reached_note' : 'target_not_reached')}</p>
                )}
            </div>
            {(execution || rebalancing) && (
                <div className="execution-notes">
                    {execution && (
                        <div className={`recommendation-diagnostic ${execution.fallback_used ? 'diagnostic-warning' : ''}`}>
                            <h4 className="diagnostic-title">{t('execution_allocation_diagnostics')}</h4>
                            <p className="diagnostic-copy">
                                {t('purchase_schedule_conditional').replace('{days}', execution.planned_purchase_days ?? 21).replace('{calendarDays}', execution.planning_period_days ?? 30)} {execution.purchase_dates?.join(', ')}
                            </p>
                            <p className="diagnostic-copy">
                                {t('execution_status')}: {execution.status}
                                {' · '}{t('execution_unspent')}: {money(execution.account_unspent_budget ?? execution.unspent_budget)}
                            </p>
                            {execution.unspent_reason_label && <p className="diagnostic-copy">{t('execution_unspent_reason')}: {execution.unspent_reason_label}</p>}
                            {execution.tracking_error_before != null && (
                                <p className="diagnostic-copy">{t('tracking_error')}: {percent(execution.tracking_error_before)} → {percent(execution.tracking_error_after)}</p>
                            )}
                            {Object.keys(execution.substitute_purchases || {}).length > 0 && <p className="diagnostic-copy">{t('substitute_purchase_note')}</p>}
                        </div>
                    )}
                    {rebalancing && (
                        <div className={`recommendation-diagnostic ${rebalancing.policy_decision === 'planner_unexecutable' ? 'diagnostic-warning' : ''}`}>
                            <h4 className="diagnostic-title">{t('rebalance_status')}</h4>
                            {rebalancing.policy_decision && <strong>{t(`decision_${rebalancing.policy_decision}`)}</strong>}
                            {rebalancing.status && <p className="diagnostic-copy">{t(`rebalance_${rebalancing.status}`)}</p>}
                            {Object.entries(rebalancing.conditional_buys_after_settlement || {}).map(([code, amount]) => (
                                <p className="diagnostic-copy" key={code}>{result.fund_names?.[code] || code}: {money(amount)} · {t('conditional_buy')}</p>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

function RiskDetails({ result, t }) {
    const risk = result.optimizer_info;
    const projected = result.projected_account_risk;
    const ratios = [
        ['base_non_riskfree_ratio', result.base_non_riskfree_fund_ratio],
        ['final_non_riskfree_ratio', result.final_non_riskfree_fund_ratio],
        ['safe_sleeve_ratio', result.base_safe_sleeve_ratio],
        ['residual_cash_ratio', result.residual_cash_ratio],
        ['actual_risk_ratio', result.actual_risk_ratio],
        ['target_equity_exposure', result.target_equity_exposure],
        ['target_risk_exposure', result.target_risk_asset_exposure]
    ].filter(([, value]) => Number.isFinite(value));
    if (!ratios.length && !risk?.cvar_confidence_status && !projected) return null;

    return (
        <details className="workbench-drawer risk-drawer">
            <summary>{t('workbench_risk_details')}</summary>
            <div className="drawer-content">
                {ratios.length > 0 && (
                    <dl className="diagnostic-metrics">
                        {ratios.map(([label, value]) => <div key={label}><dt>{t(label)}</dt><dd>{percent(value, 1)}</dd></div>)}
                    </dl>
                )}
                {risk?.cvar_confidence_status && (
                    <div className={`recommendation-diagnostic ${risk.cvar_warning_only ? 'diagnostic-warning' : ''}`}>
                        <h4 className="diagnostic-title">{t('risk_diagnostics')}</h4>
                        <p className="diagnostic-copy">
                            {t('risk_data_source')}: {risk.cvar_data_source ? t(`risk_source_${risk.cvar_data_source}`) : '—'}
                            {' · '}{t('risk_horizon')}: {risk.risk_horizon_days ?? '—'} {t('trading_days')}
                            {' · '}{t('risk_observations')}: {risk.cvar_return_observations ?? '—'}
                            {' / '}{t('risk_effective_observations')}: {risk.cvar_effective_return_observations ?? '—'}
                            {' · '}{t('risk_tail_samples')}: {risk.cvar_effective_tail_count ?? '—'}
                        </p>
                        {risk.cvar_warning_only && <p className="diagnostic-copy">{t('cvar_low_confidence_warning')}</p>}
                    </div>
                )}
                {projected && (
                    <div className="recommendation-diagnostic">
                        <h4 className="diagnostic-title">{t('projected_account_risk')}</h4>
                        <p className="diagnostic-copy">{t('projected_account_risk_help')}</p>
                        <p className="diagnostic-copy">CVaR: {percent(projected.cvar_loss)} · {t('max_drawdown')}: {percent(projected.max_drawdown)}</p>
                        {projected.status !== 'adequate' && <p className="diagnostic-copy">{t('cvar_low_confidence_warning')}</p>}
                    </div>
                )}
            </div>
        </details>
    );
}

function ExecutionTable({ result, t, language }) {
    const headers = ['table_fund', 'table_action', 'table_current', 'table_amount', 'workbench_target_deviation',
        'table_target', 'table_ideal_target', 'workbench_executable_weight', 'table_reason'];
    return (
        <div className="table-scroll-wrap" tabIndex={0} role="region" aria-label={t('workbench_trade_table')}>
            <table className="recommendation-table">
                <thead>
                    <tr>{headers.map(header => <th key={header} scope="col">{t(header)}</th>)}</tr>
                </thead>
                <tbody>
                    {result.fund_advice.map(advice => {
                        const action = getAdviceActionMeta(advice.action, t);
                        const afterTrade = advice.code === 'Cash'
                            ? result.projected_cash ?? advice.executable_holding
                            : advice.executable_holding;
                        return (
                            <tr key={advice.code} className={`trade-${action.badgeClass}${accountCodes.includes(advice.code) ? ' trade-account' : ''}`}>
                                <td>{advice.name}</td>
                                <td><span className={`action-badge ${action.badgeClass}`}>{action.label}</span></td>
                                <td>{money(advice.current_holding)}</td>
                                <td>{money(advice.amount)}</td>
                                <td>{money(result.target_deviations?.[advice.code])}</td>
                                <td>{money(afterTrade)}</td>
                                <td>{money(advice.ideal_holding ?? advice.target_holding)}</td>
                                <td>{percent(advice.executable_weight)}</td>
                                <td>{localizedAdviceReason(advice, language)}</td>
                            </tr>
                        );
                    })}
                </tbody>
            </table>
        </div>
    );
}

export default function MonthlyRecommendation({ recommendationResult: result, onExport }) {
    const { t, language } = useLanguage();
    if (!result) return null;

    return (
        <section id="step-recommendation" className="workspace-section recommendation-section" aria-labelledby="recommendation-heading" tabIndex={-1}>
            <div className="recommendation-card">
                <div className="card-header">
                    <h3 id="recommendation-heading" className="card-title recommendation-title"><ClipboardCheck size={21} />{t('recommend_title')}</h3>
                    <button type="button" className="text-link-btn" onClick={onExport} aria-label={t('export_report')}>
                        <Download size={16} />{t('export_report')}
                    </button>
                </div>
                <div className="recommendation-header">
                    <div className="recommendation-stat decision-primary">
                        <span className="recommendation-stat-label">{t('suggested_buy_total')}</span>
                        <strong className="recommendation-stat-value">{money(result.recommended_monthly_investment)}</strong>
                    </div>
                    <div className="recommendation-stat">
                        <span className="recommendation-stat-label">{t('monthly_budget_label')}</span>
                        <strong className="recommendation-stat-value">{money(result.monthly_budget)}</strong>
                        <p>{t('total_transaction_fees')}: {money(result.transaction_fees)}</p>
                    </div>
                    <div className="recommendation-stat">
                        <span className="recommendation-stat-label">{t('workbench_projected_cash')}</span>
                        <strong className="recommendation-stat-value">{money(result.projected_cash)}</strong>
                    </div>
                    <div className="recommendation-stat">
                        <span className="recommendation-stat-label">{t('suggested_target')}</span>
                        <strong className="recommendation-stat-value">{percent(result.target_fund_ratio ?? result.target_equity_ratio, 0)}</strong>
                        {result.allocation_signal && <p>{t('allocation_signal')}: {getAllocationSignalLabel(result.allocation_signal, t)}</p>}
                    </div>
                </div>
                <DecisionNotes result={result} t={t} />
                <CategoryExposure result={result} t={t} />
                {result.fund_advice && (
                    <>
                        <p className="trade-scroll-hint">{t('workbench_trade_scroll')}</p>
                        <ExecutionTable result={result} t={t} language={language} />
                    </>
                )}
                <RiskDetails result={result} t={t} />
            </div>
        </section>
    );
}
