import { policyNotes } from './monthlyPolicy';
import React, { useState } from 'react';
import { AlertTriangle, Check, ClipboardCheck, Download, Info } from 'lucide-react';
import { useLanguage } from './LanguageContext';
import { localizedAdviceReason } from './i18n/strategyTranslations';
import { ASSET_CATEGORY_OPTIONS, formatPercentValue, getAdviceActionMeta } from './portfolioViewUtils';
import AgentRadarBar from './components/agent/AgentRadarBar';

const money = value => Number.isFinite(value) ? `¥${value.toFixed(2)}` : '—';
const percent = (value, digits = 2) => Number.isFinite(value) ? formatPercentValue(value, digits) : '—';
const exposureStates = [
    ['current_category_exposures', 'workbench_exposure_current', 'current'],
    ['projected_category_exposures', 'workbench_exposure_projected', 'projected'],
    ['target_category_exposures', 'workbench_exposure_target', 'target']
];
const accountCodes = ['Cash', 'PendingCash', 'RiskFree'];
const cashOnlyCodes = ['Cash', 'PendingCash'];

function CategoryExposure({ result, t }) {
    const categories = new Set(exposureStates.flatMap(([field]) => Object.keys(result[field] || {})));
    if (categories.size === 0) return null;

    return (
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
    );
}

function DecisionNotes({ result, t }) {
    const { rebalancing, execution_allocation: execution } = result;
    const readiness = result.decision_readiness === 'manual_review_required' ? 'decision_manual_review_required' : 'decision_research_only';
    return (
        <div className="decision-notes">
            <div className="recommendation-diagnostic">
                <h4 className="diagnostic-title">{t('decision_readiness')}</h4>
                <p className="diagnostic-copy">{t(readiness)}</p>
                {result.target_reached === false && (
                    <p className="diagnostic-copy">{t(result.group_target_reached ? 'group_target_reached_note' : 'target_not_reached')}</p>
                )}
            </div>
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
                </div>
            )}
        </div>
    );
}

function RiskDetailsContent({ result, t }) {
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

function ActionCard({ item, checked, onToggle, execution, t, language, isSell }) {
    const action = getAdviceActionMeta(item.action, t);
    const feeValue = isSell ? item.sell_fee : item.buy_fee;
    const isSubstitute = item.action === 'substitute_buy' || Boolean(execution?.substitute_purchases?.[item.code]);

    return (
        <article className={`action-check-card${checked ? ' is-checked' : ''}${isSell ? ' is-sell' : ' is-buy'}`}>
            <button
                type="button"
                role="checkbox"
                aria-checked={checked}
                className="action-check-box"
                onClick={onToggle}
                aria-label={`${checked ? t('monthly_card_done') : t('monthly_card_mark_done')} ${item.name}`}
            >
                {checked && <Check size={14} aria-hidden="true" />}
            </button>
            <div className="action-card-body">
                <div className="action-card-head">
                    <div className="action-card-title-wrap">
                        <span className={`action-badge ${action.badgeClass}`}>{action.label}</span>
                        <strong>{item.name}</strong>
                        <span className="asset-code">{item.code}</span>
                        {item.limit_applied && <span className="ledger-pill ledger-pill-warning">{t('monthly_card_limit_badge')}</span>}
                        {isSubstitute && <span className="ledger-pill ledger-pill-accent">{t('monthly_card_substitute_badge')}</span>}
                    </div>
                    <div className="action-card-amount">{money(item.amount)}</div>
                </div>
                <p className="action-card-reason">{localizedAdviceReason(item, language)}</p>
                <div className="action-card-meta">
                    {Number.isFinite(feeValue) && feeValue > 0 && (
                        <span>{t('monthly_card_fee_note').replace('{fee}', money(feeValue))}</span>
                    )}
                    {item.limit_applied && !isSell && (
                        <span>
                            {t('monthly_card_batch_note')
                                .replace('{days}', execution?.planned_purchase_days ?? 21)
                                .replace('{period}', execution?.planning_period_days ?? 30)}
                        </span>
                    )}
                    {Number.isFinite(item.executable_holding) && (
                        <span>
                            {t('monthly_card_after_holding')
                                .replace('{amount}', money(item.executable_holding))
                                .replace('{weight}', percent(item.executable_weight, 1))}
                        </span>
                    )}
                </div>
            </div>
        </article>
    );
}

export default function MonthlyRecommendation({
    recommendationResult: result,
    checkedActions: externalChecked,
    onToggleChecked,
    onExport,
    hasBriefForCurrentPlan = false,
    onAskAgent
}) {
    const { t, language } = useLanguage();
    const [internalChecked, setInternalChecked] = useState({});
    if (!result) return null;

    const checked = externalChecked ?? internalChecked;
    const toggle = key => {
        if (onToggleChecked) onToggleChecked(key);
        else setInternalChecked(prev => ({ ...prev, [key]: !prev[key] }));
    };

    const adviceRows = result.fund_advice || [];
    const normAction = value => String(value || '').toLowerCase();
    const sellItems = adviceRows.filter(a => !cashOnlyCodes.includes(a.code) && ['sell', 'reduce'].includes(normAction(a.action)) && a.amount > 0);
    const buyItems = adviceRows.filter(a => !cashOnlyCodes.includes(a.code) && ['buy', 'buy_overweight', 'substitute_buy'].includes(normAction(a.action)) && a.amount > 0);
    const tradeCodes = new Set([...sellItems, ...buyItems].map(a => a.code));
    const holdItems = adviceRows.filter(a => !cashOnlyCodes.includes(a.code) && !tradeCodes.has(a.code));
    const cashRow = adviceRows.find(a => a.code === 'Cash');
    const pendingRow = adviceRows.find(a => a.code === 'PendingCash');
    const conditionalBuys = Object.entries(result.rebalancing?.conditional_buys_after_settlement || {})
        .filter(([, amount]) => Number.isFinite(amount) && amount > 0);

    const checkKeys = [
        ...sellItems.map(a => `sell:${a.code}`),
        ...buyItems.map(a => `buy:${a.code}`),
        ...conditionalBuys.map(([code]) => `cond:${code}`)
    ];
    const doneCount = checkKeys.filter(key => checked[key]).length;

    const shortfall = Number(result.cash_reserve_shortfall) || 0;
    const pendingTotal = Number(result.pending_sale_proceeds) || 0;
    const execution = result.execution_allocation;
    const unspent = Number(execution?.account_unspent_budget ?? execution?.unspent_budget) || 0;
    const anyLimitApplied = adviceRows.some(a => a.limit_applied) || Boolean(execution?.fallback_used);
    const riskWarning = Boolean(result.optimizer_info?.cvar_preference_exceeded || result.optimizer_info?.drawdown_preference_exceeded);
    const hasAlerts = shortfall > 0 || anyLimitApplied || pendingTotal > 0 || conditionalBuys.length > 0 || riskWarning;

    const hasCategories = exposureStates.some(([field]) => Object.keys(result[field] || {}).length > 0);

    return (
        <section id="step-recommendation" className="workspace-section recommendation-section" aria-labelledby="recommendation-heading" tabIndex={-1}>
            <div className="recommendation-card">
                <div className="card-header">
                    <div>
                        <h3 id="recommendation-heading" className="card-title recommendation-title">
                            <ClipboardCheck size={20} aria-hidden="true" />
                            {t('recommend_title')}
                        </h3>
                        <p className="panel-copy">{t('monthly_step3_intro')}</p>
                    </div>
                    <div className="recommendation-header-actions">
                        {checkKeys.length > 0 && (
                            <span className="ledger-pill">
                                {t('monthly_checklist_progress').replace('{done}', doneCount).replace('{total}', checkKeys.length)}
                            </span>
                        )}
                        <button type="button" className="btn btn-secondary" onClick={onExport} aria-label={t('export_report')}>
                            <Download size={15} aria-hidden="true" />
                            {t('export_report')}
                        </button>
                    </div>
                </div>

                <AgentRadarBar
                    variant="recommendation"
                    hasBriefForCurrentPlan={hasBriefForCurrentPlan}
                    onAskAgent={onAskAgent}
                />

                <div className="kpi-trio">
                    <div className="kpi-card kpi-primary">
                        <span className="kpi-label">{t('monthly_kpi_invest')}</span>
                        <strong className="kpi-value">{money(result.recommended_monthly_investment)}</strong>
                        <span className="kpi-sub">{t('monthly_budget_label')}: {money(result.monthly_budget)}</span>
                    </div>
                    <div className={`kpi-card${shortfall > 0 ? ' kpi-danger' : ''}`}>
                        <span className="kpi-label">{t('monthly_kpi_cash_after')}</span>
                        <strong className="kpi-value">{money(result.projected_cash)}</strong>
                        {shortfall > 0 ? (
                            <span className="kpi-sub kpi-sub-danger">{t('monthly_kpi_shortfall_sub').replace('{amount}', money(shortfall))}</span>
                        ) : pendingTotal > 0 ? (
                            <span className="kpi-sub">{t('monthly_kpi_pending_sub').replace('{amount}', money(pendingTotal))}</span>
                        ) : null}
                    </div>
                    <div className="kpi-card">
                        <span className="kpi-label">{t('monthly_kpi_fees')}</span>
                        <strong className="kpi-value">{money(result.transaction_fees)}</strong>
                    </div>
                </div>

                {hasAlerts && (
                    <div className="decision-alert" role="status">
                        <AlertTriangle size={18} aria-hidden="true" />
                        <div className="decision-alert-lines">
                            {shortfall > 0 && (
                                <p><strong>{t('cash_reserve_shortfall')}: {money(shortfall)}</strong></p>
                            )}
                            {anyLimitApplied && (
                                <p>
                                    <strong>{t('monthly_alert_limit_title')}</strong>
                                    {execution?.unspent_reason_label ? ` — ${execution.unspent_reason_label}` : ''}
                                </p>
                            )}
                            {(pendingTotal > 0 || conditionalBuys.length > 0) && (
                                <p>
                                    <strong>{t('monthly_alert_pending_title')}</strong>
                                    {pendingTotal > 0 ? ` (${money(pendingTotal)})` : ''}
                                </p>
                            )}
                            {riskWarning && <p>{t('risk_preference_exceeded_warning')}</p>}
                        </div>
                    </div>
                )}

                {result.policy_version && (
                    <details className="checklist-group" open={Boolean(result.sale_decisions?.length || result.return_adjustment_advisory?.gross_sell || !result.carry_confirmed)}>
                        <summary>{language === 'zh' ? '减仓依据与收益差距' : 'Sale rationale and return gap'}</summary>
                        {policyNotes(result, language).map(line => <p className="diagnostic-copy" key={line}>{line}</p>)}
                    </details>
                )}
                {sellItems.length > 0 && (
                    <div className="checklist-group">
                        <div className="checklist-group-head">
                            <h4>{t('monthly_group_sell')}</h4>
                            <p>{t('monthly_group_sell_hint')}</p>
                        </div>
                        <div className="checklist-stack">
                            {sellItems.map(item => (
                                <ActionCard
                                    key={item.code}
                                    item={item}
                                    checked={Boolean(checked[`sell:${item.code}`])}
                                    onToggle={() => toggle(`sell:${item.code}`)}
                                    execution={execution}
                                    t={t}
                                    language={language}
                                    isSell
                                />
                            ))}
                        </div>
                    </div>
                )}

                {(buyItems.length > 0 || conditionalBuys.length > 0) && (
                    <div className="checklist-group">
                        <div className="checklist-group-head">
                            <h4>{t('monthly_group_buy')}</h4>
                            <p>{t('monthly_group_buy_hint')}</p>
                        </div>
                        <div className="checklist-stack">
                            {buyItems.map(item => (
                                <ActionCard
                                    key={item.code}
                                    item={item}
                                    checked={Boolean(checked[`buy:${item.code}`])}
                                    onToggle={() => toggle(`buy:${item.code}`)}
                                    execution={execution}
                                    t={t}
                                    language={language}
                                    isSell={false}
                                />
                            ))}
                            {conditionalBuys.map(([code, amount]) => {
                                const key = `cond:${code}`;
                                const name = result.fund_names?.[code] || code;
                                return (
                                    <article key={key} className={`action-check-card is-conditional${checked[key] ? ' is-checked' : ''}`}>
                                        <button
                                            type="button"
                                            role="checkbox"
                                            aria-checked={Boolean(checked[key])}
                                            className="action-check-box"
                                            onClick={() => toggle(key)}
                                            aria-label={`${checked[key] ? t('monthly_card_done') : t('monthly_card_mark_done')} ${name}`}
                                        >
                                            {checked[key] && <Check size={14} aria-hidden="true" />}
                                        </button>
                                        <div className="action-card-body">
                                            <div className="action-card-head">
                                                <div className="action-card-title-wrap">
                                                    <span className="ledger-pill ledger-pill-warning">{t('monthly_card_pending_after_settlement')}</span>
                                                    <strong>{name}</strong>
                                                    <span className="asset-code">{code}</span>
                                                </div>
                                                <div className="action-card-amount">{money(amount)}</div>
                                            </div>
                                            <p className="action-card-reason">{t('conditional_buy')}</p>
                                        </div>
                                    </article>
                                );
                            })}
                        </div>
                    </div>
                )}

                {(cashRow || pendingRow || unspent > 0.005) && (
                    <div className="checklist-group">
                        <div className="checklist-group-head">
                            <h4>{t('monthly_group_cash_pending')}</h4>
                        </div>
                        <div className="cash-summary-box">
                            {unspent > 0.005 && (
                                <p>
                                    <Info size={15} aria-hidden="true" />
                                    <span>
                                        {t('monthly_unspent_kept_cash').replace('{amount}', money(unspent))}
                                        {execution?.unspent_reason_label
                                            ? (language === 'zh' ? `（${execution.unspent_reason_label}）` : ` (${execution.unspent_reason_label})`)
                                            : ''}
                                    </span>
                                </p>
                            )}
                            {cashRow && (
                                <p>
                                    <strong>{cashRow.name}</strong>{language === 'zh' ? '：' : ': '}{money(result.projected_cash ?? cashRow.executable_holding)}
                                    {' · '}<span>{localizedAdviceReason(cashRow, language)}</span>
                                </p>
                            )}
                            {pendingRow && (
                                <p>
                                    <strong>{pendingRow.name}</strong>{language === 'zh' ? '：' : ': '}{money(pendingRow.executable_holding)}
                                    {' · '}<span>{localizedAdviceReason(pendingRow, language)}</span>
                                </p>
                            )}
                        </div>
                    </div>
                )}

                <div className="ledger-drawers">
                    {holdItems.length > 0 && (
                        <details className="workbench-drawer">
                            <summary>{t('monthly_drawer_hold_toggle').replace('{count}', holdItems.length)}</summary>
                            <div className="drawer-content">
                                <ul className="hold-funds-list">
                                    {holdItems.map(item => (
                                        <li key={item.code}>
                                            <div>
                                                <strong>{item.name}</strong> <span className="asset-code">{item.code}</span>
                                                <p className="field-help">{localizedAdviceReason(item, language)}</p>
                                            </div>
                                            <span className="tabular-amount">{money(item.executable_holding ?? item.current_holding)}</span>
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        </details>
                    )}

                    {hasCategories && (
                        <details className="workbench-drawer">
                            <summary>{t('monthly_drawer_category_toggle')}</summary>
                            <div className="drawer-content">
                                <CategoryExposure result={result} t={t} />
                            </div>
                        </details>
                    )}

                    {(adviceRows.length > 0 || result.rebalancing || result.execution_allocation || result.target_reached === false) && (
                        <details className="workbench-drawer" data-testid="reconciliation-drawer">
                            <summary>{t('monthly_drawer_reconciliation_toggle')}</summary>
                            <div className="drawer-content">
                                <DecisionNotes result={result} t={t} />
                                {adviceRows.length > 0 && (
                                    <>
                                        <p className="trade-scroll-hint">{t('workbench_trade_scroll')}</p>
                                        <ExecutionTable result={result} t={t} language={language} />
                                    </>
                                )}
                            </div>
                        </details>
                    )}

                    <details className="workbench-drawer risk-drawer">
                        <summary>{t('monthly_drawer_risk_toggle')}</summary>
                        <RiskDetailsContent result={result} t={t} />
                    </details>
                </div>
            </div>
        </section>
    );
}
