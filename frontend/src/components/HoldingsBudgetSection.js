import React, { useState } from 'react';
import { ArrowLeft, ArrowRight, ChevronDown, FileSpreadsheet, SlidersHorizontal, X } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { useWorkbench } from '../hooks/useWorkbenchState';
import { ASSET_CATEGORY_OPTIONS } from '../portfolioViewUtils';
import HoldingsImportModal from './HoldingsImportModal';

function HoldingRow({ code, wb, t }) {
    const { fundCodes, fundNames, analysisResult, fundAssetCategories, selectedPoint, initialHoldings, handleHoldingChange, handleClearStoredHolding } = wb;
    const name = fundNames[code] || analysisResult?.fund_names?.[code] || code;
    const outsideUniverse = !fundCodes.includes(code);
    const category = ASSET_CATEGORY_OPTIONS.includes(fundAssetCategories[code]) ? fundAssetCategories[code] : 'other';
    const targetWeight = selectedPoint?.weights?.[code];

    return (
        <div className={`holding-card-row${outsideUniverse ? ' is-legacy' : ''}`}>
            <div className="holding-card-info">
                <label className="holding-name" htmlFor={`holding-${code}`}>{name}</label>
                <div className="holding-meta">
                    {name !== code && <span className="asset-code">{code}</span>}
                    {!outsideUniverse && <span className="category-tag">{t(`asset_category_${category}`)}</span>}
                    {Number.isFinite(targetWeight) && targetWeight > 1e-6 && (
                        <span className="holding-target-pill">
                            {t('monthly_holdings_target_tag').replace('{pct}', (targetWeight * 100).toFixed(1))}
                        </span>
                    )}
                </div>
                {outsideUniverse && (
                    <p className="panel-copy">
                        {t(code === 'RiskFree' ? 'legacy_riskfree_holding_help' : 'outside_universe_holding_help')}
                    </p>
                )}
            </div>
            <div className="holding-card-input">
                <div className="currency-input-wrap">
                    <span className="currency-prefix" aria-hidden="true">¥</span>
                    <input
                        id={`holding-${code}`}
                        type="number"
                        className="form-input holding-amount"
                        value={initialHoldings[code] ?? ''}
                        onChange={e => handleHoldingChange(code, e.target.value)}
                        placeholder="0"
                    />
                </div>
                {outsideUniverse && (
                    <button
                        type="button"
                        className="text-link-btn"
                        aria-label={`${t('clear_verified_holding')} ${name}`}
                        onClick={() => handleClearStoredHolding(code)}
                    >
                        {t('clear_verified_holding')}
                    </button>
                )}
            </div>
        </div>
    );
}

function StepHeader({ headingId, titleKey, introKey, onOpenImport, importNotice, t }) {
    return (
        <>
            <div className="holdings-step-head">
                <div>
                    <h3 id={headingId} className="card-title">{t(titleKey)}</h3>
                    <p className="panel-copy">{t(introKey)}</p>
                </div>
                <button type="button" className="btn btn-secondary" onClick={onOpenImport}>
                    <FileSpreadsheet size={15} aria-hidden="true" />
                    <span>{t('import_open_cta')}</span>
                </button>
            </div>
            {importNotice && <div role="status" className="inline-alert inline-alert-success">{importNotice}</div>}
        </>
    );
}

function MoneyField({ id, label, help, value, onChange, placeholder = '0', extraProps = {}, error }) {
    return (
        <div className="ledger-field-card">
            <label className="form-label" htmlFor={id}>{label}</label>
            <p className="field-help">{help}</p>
            <div className="currency-input-wrap">
                <span className="currency-prefix" aria-hidden="true">¥</span>
                <input id={id} type="number" className="form-input" value={value} onChange={e => onChange(e.target.value)} placeholder={placeholder} {...extraProps} />
            </div>
            {error && <div role="alert" className="inline-alert inline-alert-danger">{error}</div>}
        </div>
    );
}

export default function HoldingsBudgetSection({ step = 1 }) {
    const { t } = useLanguage();
    const wb = useWorkbench();
    const {
        setMonthlyStep, selectedPoint, fundCodes, fundNames, initialHoldings, currentCash, setCurrentCash,
        monthlyInvestment, setMonthlyInvestment, handleApplyHoldingsImport, hasConfirmedTarget,
        settings, handleStrategySubmit, loading, budgetError
    } = wb;
    const [importOpen, setImportOpen] = useState(false);
    const [importNotice, setImportNotice] = useState('');
    const targetHasRiskFree = Boolean(selectedPoint?.weights && Object.hasOwn(selectedPoint.weights, 'RiskFree'));

    const handleConfirmImport = plan => {
        handleApplyHoldingsImport(plan);
        const cashNote = plan.applyCash ? t('import_applied_cash_note') : '';
        setImportNotice(
            t('import_applied_banner')
                .replace('{funds}', String((plan.fundEntries?.length || 0) + (plan.riskFreeAmount != null ? 1 : 0)))
                .replace('{cashNote}', cashNote)
        );
    };

    const s = settings;
    const hasCustomExceptions = Number(s.availableCash) > 0 || Number(s.pendingProceeds) > 0
        || Number(s.pendingReserve) > 0 || Number(s.carryCash) > 0 || s.exceptionCodes.length > 0
        || Number(s.plannedPurchaseDays) !== 21 || Number(s.planningPeriodDays) !== 30
        || Number(s.rebalanceBand) !== 2 || s.rebalanceTrimMode !== 'to_band';

    const importModal = (
        <HoldingsImportModal
            open={importOpen}
            onClose={() => setImportOpen(false)}
            fundCodes={fundCodes}
            fundNames={fundNames}
            initialHoldings={initialHoldings}
            currentCash={currentCash}
            hasConfirmedTarget={hasConfirmedTarget}
            targetHasRiskFree={targetHasRiskFree}
            onConfirmImport={handleConfirmImport}
        />
    );

    if (step === 1) {
        return (
            <section id="step-holdings" className="workspace-section" aria-labelledby="monthly-step1-heading" tabIndex={-1}>
                <div className="dashboard-card wizard-card">
                    <StepHeader
                        headingId="monthly-step1-heading"
                        titleKey="monthly_step1_label"
                        introKey="monthly_step1_intro"
                        onOpenImport={() => setImportOpen(true)}
                        importNotice={importNotice}
                        t={t}
                    />
                    <div className="ledger-form-stack">
                        <MoneyField id="workbench-current-cash" label={t('monthly_cash_label')} help={t('monthly_cash_help')} value={currentCash} onChange={setCurrentCash} />
                        <MoneyField id="workbench-monthly-budget" label={t('monthly_budget_label')} help={t('monthly_budget_help')} value={monthlyInvestment} onChange={setMonthlyInvestment} placeholder={t('placeholder_money')} error={budgetError} />
                        <MoneyField id="setting-minimum_cash_reserve" label={t('monthly_reserve_label')} help={t('monthly_reserve_help')} value={s.minimumCashReserve} onChange={s.setMinimumCashReserve} extraProps={{ step: '100', min: '0' }} />

                        <fieldset className="policy-radio-group">
                            <legend>{t('monthly_sell_policy_label')}</legend>
                            <div className="policy-radio-grid">
                                {[
                                    [true, 'monthly_sell_policy_rebalance_title', 'monthly_sell_policy_rebalance_desc'],
                                    [false, 'monthly_sell_policy_contrib_title', 'monthly_sell_policy_contrib_desc']
                                ].map(([enabled, titleKey, descKey]) => (
                                    <label key={String(enabled)} className={`policy-radio-card${s.rebalanceEnabled === enabled ? ' is-selected' : ''}`}>
                                        <input type="radio" name="rebalance-enabled" checked={s.rebalanceEnabled === enabled} onChange={() => s.setRebalanceEnabled(enabled)} />
                                        <div>
                                            <strong>{t(titleKey)}</strong>
                                            <p>{t(descKey)}</p>
                                        </div>
                                    </label>
                                ))}
                            </div>
                        </fieldset>

                        <label className="form-label">
                            <input type="checkbox" checked={Boolean(s.carryConfirmed)} onChange={e => s.setCarryConfirmed(e.target.checked)} /> {t('confirm_carry')}
                        </label>

                        <div className="exceptions-wrap">
                            <button
                                type="button"
                                aria-expanded={s.showAdvancedParams}
                                aria-controls="advanced-settings"
                                className="exceptions-toggle-btn"
                                onClick={() => s.setShowAdvancedParams(!s.showAdvancedParams)}
                            >
                                <span className="exceptions-toggle-left">
                                    <SlidersHorizontal size={15} aria-hidden="true" />
                                    <span>{t('monthly_exceptions_toggle')}</span>
                                </span>
                                <span className="exceptions-toggle-right">
                                    {hasCustomExceptions && <span className="ledger-pill ledger-pill-accent">{t('monthly_exceptions_active_badge')}</span>}
                                    <ChevronDown size={16} className={s.showAdvancedParams ? 'is-rotated' : ''} aria-hidden="true" />
                                </span>
                            </button>

                            {s.showAdvancedParams && (
                                <div className="settings-panel" id="advanced-settings">
                                    <p className="settings-help">{t('monthly_exceptions_intro')}</p>
                                    <div className="settings-fields">
                                        <div className="form-group">
                                            <label className="form-label" htmlFor="available-cash">{t('available_cash')}</label>
                                            <input id="available-cash" aria-describedby="available-cash-help" className="form-input" type="number" min="0" value={s.availableCash} onChange={e => { s.setAvailableCash(e.target.value); s.setCarryConfirmed(false); }} />
                                            <p id="available-cash-help" className="field-help">{t('available_cash_help')}</p>
                                        </div>
                                        <div className="form-group">
                                            <label className="form-label" htmlFor="pending-proceeds">{t('investment_pending')}</label>
                                            <input id="pending-proceeds" className="form-input" type="number" min="0" value={s.pendingProceeds} onChange={e => s.setPendingProceeds(e.target.value)} />
                                            <p className="field-help">{t('pending_proceeds_help')}</p>
                                        </div>
                                        <div className="form-group">
                                            <p className="field-help">{t('legacy_reserve_pending')}</p>
                                            <label className="form-label" htmlFor="reserve-pending">{t('reserve_pending')}</label>
                                            <input id="reserve-pending" className="form-input" type="number" min="0" step="0.01" value={s.pendingReserve ?? 0} onChange={e => { s.setPendingReserve(e.target.value); localStorage.removeItem('pendingProceeds'); }} />
                                        </div>
                                        <div className="form-group">
                                            <label className="form-label" htmlFor="carry-cash">{t('carry_cash')}</label>
                                            <input id="carry-cash" className="form-input" type="number" min="0" step="0.01" value={s.carryCash ?? 0} onChange={e => { s.setCarryCash(e.target.value); s.setCarryConfirmed(false); }} />
                                            <p className="field-help">{t('carry_help')}</p>
                                            <label>
                                                <input type="checkbox" checked={Boolean(s.authorizeNext)} onChange={e => s.setAuthorizeNext(e.target.checked)} /> {t('simulate_next')}
                                            </label>
                                        </div>
                                    </div>

                                    <details className="settings-disclosure">
                                        <summary>{t('settings_transactions')}<span className="settings-summary">{s.exceptionCodes.length ? t('settings_has_values') : t('settings_only_if_needed')}</span></summary>
                                        <div className="settings-body">
                                            <p className="settings-help">{t('settings_exceptions_help')}</p>
                                            <div className="fund-exceptions">
                                                {s.exceptionCodes.map(code => (
                                                    <div className="fund-exception-row" key={code}>
                                                        <div className="fund-exception-name">{fundNames[code] || code}<small>{code}</small></div>
                                                        <div className="form-group">
                                                            <label htmlFor={`pending-${code}`}>{t('settings_pending_short')}</label>
                                                            <input id={`pending-${code}`} className="form-input" type="number" min="0" value={s.pendingSells[code] ?? ''} placeholder="0" onChange={e => s.updateException(code, e.target.value, s.pendingSells, s.setPendingSells)} />
                                                        </div>
                                                        <div className="form-group">
                                                            <label htmlFor={`redeem-${code}`}>{t('settings_redemption_short')}</label>
                                                            <input id={`redeem-${code}`} className="form-input" type="number" min="0" value={s.redemptionLimits[code] ?? ''} placeholder={t('settings_unlimited')} onChange={e => s.updateException(code, e.target.value, s.redemptionLimits, s.setRedemptionLimits)} />
                                                        </div>
                                                        <button type="button" className="icon-btn" onClick={() => s.removeException(code)} aria-label={`${t('settings_remove')} ${fundNames[code] || code}`}><X size={16} /></button>
                                                    </div>
                                                ))}
                                            </div>
                                            {s.exceptionCodes.length < fundCodes.length && (
                                                <div className="exception-add">
                                                    <label htmlFor="exception-fund">{t('settings_add_fund')}</label>
                                                    <select id="exception-fund" className="form-input" value="" onChange={e => { if (e.target.value) s.setAddedExceptionCodes(prev => [...prev, e.target.value]); }}>
                                                        <option value="">{t('settings_select_fund')}</option>
                                                        {fundCodes.filter(code => !s.exceptionCodes.includes(code)).map(code => <option key={code} value={code}>{fundNames[code] || code}</option>)}
                                                    </select>
                                                </div>
                                            )}
                                        </div>
                                    </details>

                                    <details className="settings-disclosure">
                                        <summary>{t('settings_schedule')}<span className="settings-summary">{Number(s.plannedPurchaseDays) !== 21 || Number(s.planningPeriodDays) !== 30 ? t('settings_has_values') : t('settings_single_purchase')}</span></summary>
                                        <div className="settings-body settings-fields">
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="setting-planning-period">{t('planning_period_days')}</label>
                                                <input id="setting-planning-period" className="form-input" type="number" step="1" min="1" value={s.planningPeriodDays} onChange={e => s.setPlanningPeriodDays(e.target.value)} />
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="setting-planned_purchase_days">{t('planned_purchase_days')}</label>
                                                <input id="setting-planned_purchase_days" className="form-input" type="number" step="1" min="1" max={s.planningPeriodDays} value={s.plannedPurchaseDays} onChange={e => s.setPlannedPurchaseDays(e.target.value)} />
                                                <p className="field-help">{t('planned_purchase_days_help')}</p>
                                            </div>
                                        </div>
                                    </details>

                                    <details className="settings-disclosure">
                                        <summary>{t('settings_model')}<span className="settings-summary">{t('settings_model_summary')}</span></summary>
                                        <div className="settings-body settings-fields">
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="rebalance-band">{t('rebalance_band')}</label>
                                                <input id="rebalance-band" className="form-input" type="number" min="0" max="100" step="0.5" value={s.rebalanceBand} onChange={e => s.setRebalanceBand(e.target.value)} />
                                                <p className="field-help">{t('rebalance_band_help')}</p>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="rebalance-trim-mode">{t('rebalance_trim_mode')}</label>
                                                <select className="form-input" id="rebalance-trim-mode" value={s.rebalanceTrimMode} onChange={e => s.setRebalanceTrimMode(e.target.value)}>
                                                    <option value="to_band">{t('trim_to_band')}</option>
                                                    <option value="to_target">{t('trim_to_target')}</option>
                                                </select>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="setting-estimation_window">{t('estimation_window')}</label>
                                                <input id="setting-estimation_window" className="form-input" type="number" step="1" min="6" value={s.estimationWindow} onChange={e => s.setEstimationWindow(e.target.value)} />
                                            </div>
                                            <div className="form-group">
                                                <label className="checkbox-label">
                                                    <input type="checkbox" checked={s.enableCvarConstraint} onChange={e => s.setEnableCvarConstraint(e.target.checked)} />
                                                    <span>{t('enable_cvar_constraint')}</span>
                                                </label>
                                                {s.enableCvarConstraint && (
                                                    <div className="settings-inline-mini">
                                                        {[
                                                            ['cvar_confidence', s.cvarConfidence, s.setCvarConfidence, { step: '1', min: '51', max: '99.8' }],
                                                            ['cvar_limit', s.cvarLimit, s.setCvarLimit, { step: '0.5', min: '0.1', max: '99' }],
                                                            ['risk_horizon_days', s.riskHorizonDays, s.setRiskHorizonDays, { step: '1', min: '5', max: '63' }]
                                                        ].map(([labelKey, val, setter, attrs]) => (
                                                            <label key={labelKey}>{t(labelKey)}<input className="form-input" type="number" value={val} onChange={e => setter(e.target.value)} {...attrs} /></label>
                                                        ))}
                                                    </div>
                                                )}
                                            </div>
                                            <div className="form-group">
                                                <label className="checkbox-label">
                                                    <input type="checkbox" checked={s.enableDrawdownConstraint} onChange={e => s.setEnableDrawdownConstraint(e.target.checked)} />
                                                    <span>{t('enable_drawdown_constraint')}</span>
                                                </label>
                                                {s.enableDrawdownConstraint && (
                                                    <label className="form-label">
                                                        {t('max_drawdown_limit')}
                                                        <input className="form-input" type="number" step="1" min="1" max="99" value={s.maxDrawdownLimit} onChange={e => s.setMaxDrawdownLimit(e.target.value)} />
                                                    </label>
                                                )}
                                            </div>
                                        </div>
                                    </details>
                                </div>
                            )}
                        </div>
                    </div>
                    <div className="wizard-footer-nav justify-end">
                        <button type="button" className="btn btn-primary btn-lg" onClick={() => setMonthlyStep(2)}>
                            {t('monthly_next_holdings')}
                            <ArrowRight size={17} aria-hidden="true" />
                        </button>
                    </div>
                </div>
                {importModal}
            </section>
        );
    }

    const holdingInputCodes = [...new Set([...fundCodes, ...Object.keys(selectedPoint?.weights || {}), ...Object.keys(initialHoldings)])];
    const legacyCodes = holdingInputCodes.filter(code => !fundCodes.includes(code));
    const prioritized = holdingInputCodes.filter(code =>
        !fundCodes.includes(code) || (selectedPoint?.weights?.[code] || 0) > 1e-12 || (parseFloat(initialHoldings[code]) || 0) > 0
    );
    const activeCodes = prioritized.length > 0 ? prioritized : holdingInputCodes;
    const inactiveCodes = holdingInputCodes.filter(code => !activeCodes.includes(code));

    return (
        <section id="step-holdings" className="workspace-section" aria-labelledby="monthly-step2-heading" tabIndex={-1}>
            <div className="dashboard-card wizard-card">
                <StepHeader
                    headingId="monthly-step2-heading"
                    titleKey="monthly_step2_label"
                    introKey="monthly_step2_intro"
                    onOpenImport={() => setImportOpen(true)}
                    importNotice={importNotice}
                    t={t}
                />
                {legacyCodes.length > 0 && (
                    <div role="alert" className="inline-alert inline-alert-warning">
                        {t('monthly_holdings_legacy_alert').replace('{count}', legacyCodes.length)}
                    </div>
                )}
                <div className="holdings-card-list">
                    {activeCodes.map(code => <HoldingRow key={code} code={code} wb={wb} t={t} />)}
                </div>
                {inactiveCodes.length > 0 && (
                    <details className="workbench-drawer">
                        <summary><span>{t('monthly_holdings_other_toggle').replace('{count}', inactiveCodes.length)}</span></summary>
                        <div className="drawer-content holdings-card-list">
                            {inactiveCodes.map(code => <HoldingRow key={code} code={code} wb={wb} t={t} />)}
                        </div>
                    </details>
                )}
                <p className="ledger-meta-note">{t('monthly_holdings_empty_hint')}</p>
                {budgetError && <div role="alert" className="inline-alert inline-alert-danger">{budgetError}</div>}
                <div className="wizard-footer-nav">
                    <button type="button" className="btn btn-secondary" onClick={() => setMonthlyStep(1)}>
                        <ArrowLeft size={16} aria-hidden="true" />
                        {t('monthly_prev_step')}
                    </button>
                    <button
                        type="button"
                        className="btn btn-primary btn-lg strategy-submit"
                        onClick={handleStrategySubmit}
                        aria-busy={loading.recommendation}
                        disabled={loading.analysis || loading.recommendation}
                    >
                        {loading.recommendation ? t('analyzing') : t('monthly_generate_cta')}
                        <ArrowRight size={17} aria-hidden="true" />
                    </button>
                </div>
            </div>
            {importModal}
        </section>
    );
}
