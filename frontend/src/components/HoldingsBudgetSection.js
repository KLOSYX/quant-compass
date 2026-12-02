import React from 'react';
import { CalendarPlus, DollarSign, Settings, Wallet, X } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { ASSET_CATEGORY_OPTIONS, formatPercentValue } from '../portfolioViewUtils';

export default function HoldingsBudgetSection({
    analysisResult, selectedPoint, fundCodes, fundNames, fundAssetCategories,
    initialHoldings, currentCash, setCurrentCash, monthlyInvestment, setMonthlyInvestment,
    handleHoldingChange, handleClearStoredHolding, showPortfolioDetails, setShowPortfolioDetails,
    settings, handleStrategySubmit, loading, budgetError
}) {
    const { t } = useLanguage();
    const {
        rebalanceEnabled, setRebalanceEnabled, rebalanceTrimMode, setRebalanceTrimMode,
        showAdvancedParams, setShowAdvancedParams, minimumCashReserve, setMinimumCashReserve,
        availableCash, setAvailableCash, pendingProceeds, setPendingProceeds,
        exceptionCodes, pendingSells, setPendingSells, redemptionLimits, setRedemptionLimits,
        updateException, removeException, setAddedExceptionCodes, plannedPurchaseDays,
        setPlannedPurchaseDays, planningPeriodDays, setPlanningPeriodDays, rebalanceBand,
        setRebalanceBand, estimationWindow, setEstimationWindow, enableCvarConstraint,
        setEnableCvarConstraint, cvarConfidence, setCvarConfidence, cvarLimit, setCvarLimit,
        riskHorizonDays, setRiskHorizonDays, enableDrawdownConstraint, setEnableDrawdownConstraint,
        maxDrawdownLimit, setMaxDrawdownLimit
    } = settings;
    const holdingInputCodes = [...new Set([
        ...fundCodes, ...Object.keys(selectedPoint.weights), ...Object.keys(initialHoldings)
    ])];

    return (
            <section id="step-holdings" className="workspace-section" aria-labelledby="holdings-heading" tabIndex={-1}>
                <div className="dashboard-card">
                    <div className="card-header">
                        <h3 id="holdings-heading" className="card-title"><Settings size={20} className="card-icon" /> {t('strategy_title')}</h3>
                    </div>
                    <div className="strategy-stack">
                        <div className="strategy-callout">
                            {analysisResult?.recommended_point_index !== null && analysisResult?.recommended_point_index !== undefined && analysisResult?.efficient_frontier?.[analysisResult.recommended_point_index] === selectedPoint && (
                                <div className="text-sm text-sky-400 font-medium mb-2">{t('auto_selected_plan')}</div>
                            )}
                            <p className="panel-copy">{t('manual_override_hint')}</p>
                            <div className="inline-actions strategy-actions">
                            <button type="button" className="text-link-btn" aria-expanded={showPortfolioDetails} onClick={() => setShowPortfolioDetails(prev => !prev)}>
                                    <Settings size={14} />
                                    {showPortfolioDetails ? t('hide_base_portfolio') : t('view_base_portfolio')}
                                </button>
                            </div>
                            {showPortfolioDetails && (
                                <div className="details-grid">
                                    <div className="detail-panel">
                                        <h4>{t('selected_metrics')}</h4>
                                        <div className="detail-row">
                                            <span>{t('expected_return')}</span>
                                            <span className="metric-value metric-success">{formatPercentValue(selectedPoint.return)}</span>
                                        </div>
                                        <div className="detail-row">
                                            <span>{t('expected_risk')}</span>
                                            <span className="metric-value metric-warning">{formatPercentValue(selectedPoint.risk)}</span>
                                        </div>
                                    </div>
                                    <div className="detail-panel">
                                        <h4>{t('base_portfolio')}</h4>
                                        <table className="data-table">
                                            <thead><tr><th>{t('header_fund')}</th><th>{t('effective_risky_weight')}</th></tr></thead>
                                            <tbody>
                                                {Object.entries(selectedPoint.weights || {}).map(([code, weight]) => (
                                                    <tr key={`effective-${code}`}>
                                                        <td className="text-sm">{fundNames[code] || analysisResult?.fund_names?.[code] || code} <span className="text-slate-500 text-xs">({code})</span></td>
                                                        <td className="font-mono text-sky-400">{(weight * 100).toFixed(2)}%</td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>
                                </div>
                            )}
                        </div>

                        <div>
                            <h5 className="subsection-title"><DollarSign size={18} /> {t('current_holdings_monthly')}</h5>

                            <div className="holdings-input-grid">
                                <div>
                                    <label className="form-label" htmlFor="workbench-current-cash"><Wallet size={16} />{t('current_cash')}</label>
                                <p>{t('workbench_cash_help')}</p>
                                    <input id="workbench-current-cash" type="number" className="form-input" value={currentCash} onChange={(e) => { setCurrentCash(e.target.value); localStorage.setItem('currentCash', e.target.value); }} placeholder="0" />
                                </div>
                                <div>
                                    <label className="form-label" htmlFor="workbench-monthly-budget"><CalendarPlus size={16} />{t('monthly_budget')}</label>
                                <p>{t('workbench_budget_help')}</p>
                                    <input id="workbench-monthly-budget" type="number" className="form-input" value={monthlyInvestment} onChange={(e) => { setMonthlyInvestment(e.target.value); localStorage.setItem('monthlyInvestment', e.target.value); }} placeholder={t('placeholder_money')} />
                                </div>
                            </div>

                            <div className="holdings-table-wrap">
                                <table className="data-table">
                                    <thead><tr><th>{t('current_holding_val')}</th><th>{t('input_amount')}</th></tr></thead>
                                    <tbody>
                                        {holdingInputCodes.map(code => {
                                            const name = fundNames[code] || analysisResult?.fund_names?.[code] || code;
                                            const outsideUniverse = !fundCodes.includes(code);
                                        const category = ASSET_CATEGORY_OPTIONS.includes(fundAssetCategories[code])
                                            ? fundAssetCategories[code] : 'other';
                                            return <tr key={code}>
                                                <td>
                                                    <label className="holding-name" htmlFor={`holding-${code}`}>{name}</label>
                                                <div className="holding-meta">
                                                    {name !== code && <span className="asset-code">{code}</span>}
                                            {!outsideUniverse && <span className="category-tag">{t(`asset_category_${category}`)}</span>}
                                                    {Number.isFinite(selectedPoint.weights[code]) && (
                                                        <span>{t('target_weight')} <strong>{formatPercentValue(selectedPoint.weights[code])}</strong></span>
                                                    )}
                                                </div>
                                                    {outsideUniverse && <p className="panel-copy">{t(code === 'RiskFree' ? 'legacy_riskfree_holding_help' : 'outside_universe_holding_help')}</p>}
                                                </td>
                                                <td>
                                                    <input id={`holding-${code}`} type="number" className="form-input holding-amount" value={initialHoldings[code] ?? ''} onChange={(e) => handleHoldingChange(code, e.target.value)} placeholder="0" />
                                                    {outsideUniverse && <button type="button" className="text-link-btn" aria-label={`${t('clear_verified_holding')} ${name}`} onClick={() => handleClearStoredHolding(code)}>{t('clear_verified_holding')}</button>}
                                                </td>
                                            </tr>;
                                        })}
                                    </tbody>
                                </table>
                            </div>

                            <button type="button" aria-expanded={showAdvancedParams} aria-controls="advanced-settings" className="text-link-btn advanced-toggle" onClick={() => setShowAdvancedParams(!showAdvancedParams)}>
                                <Settings size={14} />
                                {showAdvancedParams ? t('collapse_advanced') : t('expand_advanced')}
                            </button>

                            {showAdvancedParams && (
                                <div className="settings-panel" id="advanced-settings">
                                    <p className="settings-help">{t('settings_intro')}</p>
                                    <div className="settings-fields">
                                        <div className="form-group">
                                            <label className="form-label text-xs" htmlFor="setting-minimum_cash_reserve">{t('minimum_cash_reserve')}</label>
                                            <input id="setting-minimum_cash_reserve" className="form-input text-sm" type="number" step="100" min="0" value={minimumCashReserve} onChange={(e) => { setMinimumCashReserve(e.target.value); localStorage.setItem('minimumCashReserve', e.target.value); }} />
                                            <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('minimum_cash_reserve_help')}</p>
                                        </div>
                                        <div className="form-group">
                                            <label className="form-label text-xs" htmlFor="available-cash">{t('available_cash')}</label>
                                            <input id="available-cash" className="form-input text-sm" type="number" min="0" value={availableCash} onChange={e => { setAvailableCash(e.target.value); localStorage.setItem('availableCash', e.target.value); }} />
                                        </div>
                                    </div>
                                    <details className="settings-disclosure">
                                        <summary>{t('settings_transactions')}<span className="settings-summary">{exceptionCodes.length || Number(pendingProceeds) ? t('settings_has_values') : t('settings_only_if_needed')}</span></summary>
                                        <div className="settings-body">
                                            <div className="form-group">
                                                <label className="form-label text-xs" htmlFor="pending-proceeds">{t('pending_proceeds')}</label>
                                                <input id="pending-proceeds" className="form-input text-sm" type="number" min="0" value={pendingProceeds} onChange={e => { setPendingProceeds(e.target.value); localStorage.setItem('pendingProceeds', e.target.value); }} />
                                                <p className="text-[11px] text-slate-400">{t('pending_proceeds_help')}</p>
                                            </div>
                                            <p className="settings-help">{t('settings_exceptions_help')}</p>
                                            <div className="fund-exceptions">
                                                {exceptionCodes.map(code => (
                                                    <div className="fund-exception-row" key={code}>
                                                        <div className="fund-exception-name">{fundNames[code] || code}<small>{code}</small></div>
                                                        <div className="form-group">
                                                            <label htmlFor={`pending-${code}`}>{t('settings_pending_short')}</label>
                                                            <input id={`pending-${code}`} className="form-input" type="number" min="0" value={pendingSells[code] ?? ''} placeholder="0" onChange={e => updateException(code, e.target.value, pendingSells, setPendingSells, 'pendingSells')} />
                                                        </div>
                                                        <div className="form-group">
                                                            <label htmlFor={`redeem-${code}`}>{t('settings_redemption_short')}</label>
                                                            <input id={`redeem-${code}`} className="form-input" type="number" min="0" value={redemptionLimits[code] ?? ''} placeholder={t('settings_unlimited')} onChange={e => updateException(code, e.target.value, redemptionLimits, setRedemptionLimits, 'redemptionLimits')} />
                                                        </div>
                                                        <button type="button" className="text-link-btn exception-remove" onClick={() => removeException(code)} aria-label={`${t('settings_remove')} ${fundNames[code] || code}`}><X size={16} /></button>
                                                    </div>
                                                ))}
                                            </div>
                                            {exceptionCodes.length < fundCodes.length && <div className="exception-add">
                                                <label htmlFor="exception-fund">{t('settings_add_fund')}</label>
                                                <select id="exception-fund" className="form-input" value="" onChange={e => { if (e.target.value) setAddedExceptionCodes(previous => [...previous, e.target.value]); }}>
                                                    <option value="">{t('settings_select_fund')}</option>
                                                    {fundCodes.filter(code => !exceptionCodes.includes(code)).map(code => <option key={code} value={code}>{fundNames[code] || code}</option>)}
                                                </select>
                                            </div>}
                                        </div>
                                    </details>
                                    <details className="settings-disclosure">
                                        <summary>{t('settings_schedule')}<span className="settings-summary">{Number(plannedPurchaseDays) !== 21 || Number(planningPeriodDays) !== 30 ? t('settings_has_values') : t('settings_single_purchase')}</span></summary>
                                        <div className="settings-body settings-fields">
                                            <div className="form-group">
                                                <label className="form-label text-xs" htmlFor="setting-planning-period">{t('planning_period_days')}</label>
                                                <input id="setting-planning-period" className="form-input text-sm" type="number" step="1" min="1" value={planningPeriodDays} onChange={e => { setPlanningPeriodDays(e.target.value); localStorage.setItem('planningPeriodDays', e.target.value); }} />
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label text-xs" htmlFor="setting-planned_purchase_days">{t('planned_purchase_days')}</label>
                                                <input id="setting-planned_purchase_days" className="form-input text-sm" type="number" step="1" min="1" max={planningPeriodDays} value={plannedPurchaseDays} onChange={(e) => { setPlannedPurchaseDays(e.target.value); localStorage.setItem('estimatedTradingDays', e.target.value); }} />
                                                <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('planned_purchase_days_help')}</p>
                                            </div>

                                        </div>
                                    </details>
                                    <details className="settings-disclosure">
                                        <summary>{t('settings_model')}<span className="settings-summary">{t('settings_model_summary')}</span></summary>
                                        <div className="settings-body settings-fields">
                                            <div className="form-group">
                                                <label className="form-label text-xs" htmlFor="rebalance-band">{t('rebalance_band')}</label>
                                                <input id="rebalance-band" className="form-input text-sm" type="number" min="0" max="100" step="0.5" value={rebalanceBand} onChange={e => { setRebalanceBand(e.target.value); localStorage.setItem('rebalanceBand', e.target.value); }} />
                                                <p className="text-[11px] text-slate-400">{t('rebalance_band_help')}</p>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="rebalance-trim-mode">{t('rebalance_trim_mode')}</label>
                                                <select className="form-input" id="rebalance-trim-mode" value={rebalanceTrimMode}
                                                    onChange={event => setRebalanceTrimMode(event.target.value)}>
                                                    <option value="to_band">{t('trim_to_band')}</option>
                                                    <option value="to_target">{t('trim_to_target')}</option>
                                                </select>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label text-xs" htmlFor="setting-estimation_window">{t('estimation_window')}</label>
                                                <input id="setting-estimation_window" className="form-input text-sm" type="number" step="1" min="6" value={estimationWindow} onChange={(e) => { setEstimationWindow(e.target.value); localStorage.setItem('estimationWindow', e.target.value); }} />
                                                <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('estimation_window_help')}</p>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label text-xs">{t('constraint_priority_note')}</label>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label text-xs flex items-center gap-2">
                                                    <input
                                                        type="checkbox"
                                                        checked={enableCvarConstraint}
                                                        onChange={(e) => {
                                                            setEnableCvarConstraint(e.target.checked);
                                                            localStorage.setItem('enableCvarConstraint', JSON.stringify(e.target.checked));
                                                        }}
                                                    />
                                                    {t('enable_cvar_constraint')}
                                                </label>
                                                <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('enable_cvar_constraint_help')}</p>
                                            </div>
                                            {enableCvarConstraint && (
                                                <>
                                                    <div className="form-group">
                                                        <label className="form-label text-xs">{t('cvar_confidence')}</label>
                                                        <input className="form-input text-sm" type="number" step="1" min="51" max="99.8" value={cvarConfidence} onChange={(e) => { setCvarConfidence(e.target.value); localStorage.setItem('cvarConfidence', e.target.value); }} />
                                                        <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('cvar_confidence_help')}</p>
                                                    </div>
                                                    <div className="form-group">
                                                        <label className="form-label text-xs">{t('cvar_limit')}</label>
                                                        <input className="form-input text-sm" type="number" step="0.5" min="0.1" max="99" value={cvarLimit} onChange={(e) => { setCvarLimit(e.target.value); localStorage.setItem('cvarLimit', e.target.value); }} />
                                                        <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('cvar_limit_help')}</p>
                                                    </div>
                                                    <div className="form-group">
                                                        <label className="form-label text-xs">{t('risk_horizon_days')}</label>
                                                        <input className="form-input text-sm" type="number" step="1" min="5" max="63" value={riskHorizonDays} onChange={(e) => { setRiskHorizonDays(e.target.value); localStorage.setItem('riskHorizonDays', e.target.value); }} />
                                                        <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('risk_horizon_days_help')}</p>
                                                    </div>
                                                </>
                                            )}
                                            <div className="form-group">
                                                <label className="form-label text-xs flex items-center gap-2">
                                                    <input
                                                        type="checkbox"
                                                        checked={enableDrawdownConstraint}
                                                        onChange={(e) => {
                                                            setEnableDrawdownConstraint(e.target.checked);
                                                            localStorage.setItem('enableDrawdownConstraint', JSON.stringify(e.target.checked));
                                                        }}
                                                    />
                                                    {t('enable_drawdown_constraint')}
                                                </label>
                                                <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('enable_drawdown_constraint_help')}</p>
                                            </div>
                                            {enableDrawdownConstraint && (
                                                <div className="form-group">
                                                    <label className="form-label text-xs">{t('max_drawdown_limit')}</label>
                                                    <input className="form-input text-sm" type="number" step="1" min="1" max="99" value={maxDrawdownLimit} onChange={(e) => { setMaxDrawdownLimit(e.target.value); localStorage.setItem('maxDrawdownLimit', e.target.value); }} />
                                                    <p className="text-[11px] text-slate-400 mt-1 leading-4">{t('max_drawdown_limit_help')}</p>
                                                </div>
                                            )}


                                        </div>
                                    </details>
                                </div>
                            )}

                            <fieldset className="execution-mode">
                                <legend>{t('execution_mode')}</legend>
                                {[true, false].map(enabled => (
                                    <label key={String(enabled)}>
                                        <input type="radio" name="rebalance-enabled" checked={rebalanceEnabled === enabled}
                                            onChange={() => setRebalanceEnabled(enabled)} />
                                        {t(enabled ? 'mode_allow_sales' : 'mode_new_funds')}
                                    </label>
                                ))}
                                <p className="panel-copy">{t('execution_mode_scope')}</p>
                            </fieldset>
                            <button type="button" className="btn btn-primary strategy-submit" onClick={handleStrategySubmit} disabled={loading.analysis || loading.strategy || loading.recommendation}>
                                {loading.strategy || loading.recommendation ? t('analyzing') : t('start_analysis_btn')}
                            </button>
                            {budgetError && (
                                <div role="alert" className="inline-alert inline-alert-danger">{budgetError}</div>
                            )}
                        </div>
                    </div>
                </div>
        </section>
    );
}
