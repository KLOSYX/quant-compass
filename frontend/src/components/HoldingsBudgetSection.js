import React, { useState } from 'react';
import { ArrowLeft, ArrowRight, ChevronDown, FileSpreadsheet, SlidersHorizontal, X } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { ASSET_CATEGORY_OPTIONS } from '../portfolioViewUtils';
import HoldingsImportModal from './HoldingsImportModal';

function HoldingRow({
    code,
    fundCodes,
    fundNames,
    analysisResult,
    fundAssetCategories,
    selectedPoint,
    initialHoldings,
    handleHoldingChange,
    handleClearStoredHolding,
    t
}) {
    const name = fundNames[code] || analysisResult?.fund_names?.[code] || code;
    const outsideUniverse = !fundCodes.includes(code);
    const category = ASSET_CATEGORY_OPTIONS.includes(fundAssetCategories[code])
        ? fundAssetCategories[code] : 'other';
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

export default function HoldingsBudgetSection({
    step = 1,
    onNextStep,
    onPrevStep,
    analysisResult,
    selectedPoint,
    fundCodes,
    fundNames,
    fundAssetCategories,
    initialHoldings,
    currentCash,
    setCurrentCash,
    monthlyInvestment,
    setMonthlyInvestment,
    handleHoldingChange,
    handleClearStoredHolding,
    handleApplyHoldingsImport,
    hasConfirmedTarget = false,
    settings,
    handleStrategySubmit,
    loading,
    budgetError
}) {
    const { t } = useLanguage();
    const [importOpen, setImportOpen] = useState(false);
    const [importNotice, setImportNotice] = useState('');
    const targetHasRiskFree = Boolean(selectedPoint?.weights && Object.hasOwn(selectedPoint.weights, 'RiskFree'));
    const handleConfirmImport = plan => {
        if (!handleApplyHoldingsImport) return;
        handleApplyHoldingsImport(plan);
        const cashNote = plan.applyCash ? t('import_applied_cash_note') : '';
        setImportNotice(
            t('import_applied_banner')
                .replace('{funds}', String((plan.fundEntries?.length || 0) + (plan.riskFreeAmount != null ? 1 : 0)))
                .replace('{cashNote}', cashNote)
        );
    };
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

    const hasCustomExceptions = Number(availableCash) > 0
        || Number(pendingProceeds) > 0 || Number(settings.pendingReserve) > 0 || Number(settings.carryCash) > 0
        || exceptionCodes.length > 0
        || Number(plannedPurchaseDays) !== 21
        || Number(planningPeriodDays) !== 30
        || Number(rebalanceBand) !== 2
        || rebalanceTrimMode !== 'to_band';

    const importModal = handleApplyHoldingsImport ? (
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
    ) : null;

    if (step === 1) {
        return (
            <section id="step-holdings" className="workspace-section" aria-labelledby="monthly-step1-heading" tabIndex={-1}>
                <div className="dashboard-card wizard-card">
                    <div className="holdings-step-head">
                        <div>
                            <h3 id="monthly-step1-heading" className="card-title">{t('monthly_step1_label')}</h3>
                            <p className="panel-copy">{t('monthly_step1_intro')}</p>
                        </div>
                        {handleApplyHoldingsImport && (
                            <button type="button" className="btn btn-secondary" onClick={() => setImportOpen(true)}>
                                <FileSpreadsheet size={15} aria-hidden="true" />
                                <span>{t('import_open_cta')}</span>
                            </button>
                        )}
                    </div>
                    {importNotice && (
                        <div role="status" className="inline-alert inline-alert-success">{importNotice}</div>
                    )}

                    <div className="ledger-form-stack">
                        <div className="ledger-field-card">
                            <label className="form-label" htmlFor="workbench-current-cash">{t('monthly_cash_label')}</label>
                            <p className="field-help">{t('monthly_cash_help')}</p>
                            <div className="currency-input-wrap">
                                <span className="currency-prefix" aria-hidden="true">¥</span>
                                <input
                                    id="workbench-current-cash"
                                    type="number"
                                    className="form-input"
                                    value={currentCash}
                                    onChange={e => { setCurrentCash(e.target.value); localStorage.setItem('currentCash', e.target.value); }}
                                    placeholder="0"
                                />
                            </div>
                        </div>

                        <div className="ledger-field-card">
                            <label className="form-label" htmlFor="workbench-monthly-budget">{t('monthly_budget_label')}</label>
                            <p className="field-help">{t('monthly_budget_help')}</p>
                            <div className="currency-input-wrap">
                                <span className="currency-prefix" aria-hidden="true">¥</span>
                                <input
                                    id="workbench-monthly-budget"
                                    type="number"
                                    className="form-input"
                                    value={monthlyInvestment}
                                    onChange={e => { setMonthlyInvestment(e.target.value); localStorage.setItem('monthlyInvestment', e.target.value); }}
                                    placeholder={t('placeholder_money')}
                                />
                            </div>
                            {budgetError && <div role="alert" className="inline-alert inline-alert-danger">{budgetError}</div>}
                        </div>

                        <div className="ledger-field-card">
                            <label className="form-label" htmlFor="setting-minimum_cash_reserve">{t('monthly_reserve_label')}</label>
                            <p className="field-help">{t('monthly_reserve_help')}</p>
                            <div className="currency-input-wrap">
                                <span className="currency-prefix" aria-hidden="true">¥</span>
                                <input
                                    id="setting-minimum_cash_reserve"
                                    type="number"
                                    step="100"
                                    min="0"
                                    className="form-input"
                                    value={minimumCashReserve}
                                    onChange={e => { setMinimumCashReserve(e.target.value); localStorage.setItem('minimumCashReserve', e.target.value); }}
                                    placeholder="0"
                                />
                            </div>
                        </div>

                        <fieldset className="policy-radio-group">
                            <legend>{t('monthly_sell_policy_label')}</legend>
                            <div className="policy-radio-grid">
                                {[
                                    [true, 'monthly_sell_policy_rebalance_title', 'monthly_sell_policy_rebalance_desc'],
                                    [false, 'monthly_sell_policy_contrib_title', 'monthly_sell_policy_contrib_desc']
                                ].map(([enabled, titleKey, descKey]) => (
                                    <label key={String(enabled)} className={`policy-radio-card${rebalanceEnabled === enabled ? ' is-selected' : ''}`}>
                                        <input
                                            type="radio"
                                            name="rebalance-enabled"
                                            checked={rebalanceEnabled === enabled}
                                            onChange={() => setRebalanceEnabled(enabled)}
                                        />
                                        <div>
                                            <strong>{t(titleKey)}</strong>
                                            <p>{t(descKey)}</p>
                                        </div>
                                    </label>
                                ))}
                            </div>
                        </fieldset>

                        <label className="form-label">
                            <input type="checkbox" checked={Boolean(settings.carryConfirmed)}
                                    onChange={e => settings.setCarryConfirmed(e.target.checked)} /> {t('confirm_carry')}
                        </label>
                        <div className="exceptions-wrap">
                            <button
                                type="button"
                                aria-expanded={showAdvancedParams}
                                aria-controls="advanced-settings"
                                className="exceptions-toggle-btn"
                                onClick={() => setShowAdvancedParams(!showAdvancedParams)}
                            >
                                <span className="exceptions-toggle-left">
                                    <SlidersHorizontal size={15} aria-hidden="true" />
                                    <span>{t('monthly_exceptions_toggle')}</span>
                                </span>
                                <span className="exceptions-toggle-right">
                                    {hasCustomExceptions && <span className="ledger-pill ledger-pill-accent">{t('monthly_exceptions_active_badge')}</span>}
                                    <ChevronDown size={16} className={showAdvancedParams ? 'is-rotated' : ''} aria-hidden="true" />
                                </span>
                            </button>

                            {showAdvancedParams && (
                                <div className="settings-panel" id="advanced-settings">
                                    <p className="settings-help">{t('monthly_exceptions_intro')}</p>
                                    <div className="settings-fields">
                                        <div className="form-group">
                                            <label className="form-label" htmlFor="available-cash">{t('available_cash')}</label>
                                            <input id="available-cash" aria-describedby="available-cash-help" className="form-input" type="number" min="0" value={availableCash} onChange={e => { setAvailableCash(e.target.value); settings.setCarryConfirmed(false); }} />
                                            <p id="available-cash-help" className="field-help">{t('available_cash_help')}</p>
                                        </div>
                                        <div className="form-group">
                                            <label className="form-label" htmlFor="pending-proceeds">{t('investment_pending')}</label>
                                            <input id="pending-proceeds" className="form-input" type="number" min="0" value={pendingProceeds} onChange={e => { setPendingProceeds(e.target.value); }} />
                                            <p className="field-help">{t('pending_proceeds_help')}</p>
                                        </div>
                                        <div className="form-group">
                                            <p className="field-help">{t('legacy_reserve_pending')}</p>
                                            <label className="form-label" htmlFor="reserve-pending">{t('reserve_pending')}</label>
                                            <input id="reserve-pending" className="form-input" type="number" min="0" step="0.01" value={settings.pendingReserve ?? 0}
                                                onChange={e => { settings.setPendingReserve(e.target.value); localStorage.removeItem('pendingProceeds'); }} />
                                        </div>
                                        <div className="form-group">
                                            <label className="form-label" htmlFor="carry-cash">{t('carry_cash')}</label>
                                            <input id="carry-cash" className="form-input" type="number" min="0" step="0.01" value={settings.carryCash ?? 0}
                                                onChange={e => { settings.setCarryCash(e.target.value); settings.setCarryConfirmed(false); }} />
                                            <p className="field-help">{t('carry_help')}</p>
                                            <label><input type="checkbox" checked={Boolean(settings.authorizeNext)}
                                                onChange={e => settings.setAuthorizeNext(e.target.checked)} /> {t('simulate_next')}</label>
                                        </div>
                                    </div>

                                    <details className="settings-disclosure">
                                        <summary>{t('settings_transactions')}<span className="settings-summary">{exceptionCodes.length ? t('settings_has_values') : t('settings_only_if_needed')}</span></summary>
                                        <div className="settings-body">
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
                                                        <button type="button" className="icon-btn" onClick={() => removeException(code)} aria-label={`${t('settings_remove')} ${fundNames[code] || code}`}><X size={16} /></button>
                                                    </div>
                                                ))}
                                            </div>
                                            {exceptionCodes.length < fundCodes.length && (
                                                <div className="exception-add">
                                                    <label htmlFor="exception-fund">{t('settings_add_fund')}</label>
                                                    <select id="exception-fund" className="form-input" value="" onChange={e => { if (e.target.value) setAddedExceptionCodes(prev => [...prev, e.target.value]); }}>
                                                        <option value="">{t('settings_select_fund')}</option>
                                                        {fundCodes.filter(code => !exceptionCodes.includes(code)).map(code => <option key={code} value={code}>{fundNames[code] || code}</option>)}
                                                    </select>
                                                </div>
                                            )}
                                        </div>
                                    </details>

                                    <details className="settings-disclosure">
                                        <summary>{t('settings_schedule')}<span className="settings-summary">{Number(plannedPurchaseDays) !== 21 || Number(planningPeriodDays) !== 30 ? t('settings_has_values') : t('settings_single_purchase')}</span></summary>
                                        <div className="settings-body settings-fields">
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="setting-planning-period">{t('planning_period_days')}</label>
                                                <input id="setting-planning-period" className="form-input" type="number" step="1" min="1" value={planningPeriodDays} onChange={e => { setPlanningPeriodDays(e.target.value); localStorage.setItem('planningPeriodDays', e.target.value); }} />
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="setting-planned_purchase_days">{t('planned_purchase_days')}</label>
                                                <input id="setting-planned_purchase_days" className="form-input" type="number" step="1" min="1" max={planningPeriodDays} value={plannedPurchaseDays} onChange={e => { setPlannedPurchaseDays(e.target.value); localStorage.setItem('estimatedTradingDays', e.target.value); }} />
                                                <p className="field-help">{t('planned_purchase_days_help')}</p>
                                            </div>
                                        </div>
                                    </details>

                                    <details className="settings-disclosure">
                                        <summary>{t('settings_model')}<span className="settings-summary">{t('settings_model_summary')}</span></summary>
                                        <div className="settings-body settings-fields">
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="rebalance-band">{t('rebalance_band')}</label>
                                                <input id="rebalance-band" className="form-input" type="number" min="0" max="100" step="0.5" value={rebalanceBand} onChange={e => { setRebalanceBand(e.target.value); localStorage.setItem('rebalanceBand', e.target.value); }} />
                                                <p className="field-help">{t('rebalance_band_help')}</p>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="rebalance-trim-mode">{t('rebalance_trim_mode')}</label>
                                                <select className="form-input" id="rebalance-trim-mode" value={rebalanceTrimMode} onChange={event => setRebalanceTrimMode(event.target.value)}>
                                                    <option value="to_band">{t('trim_to_band')}</option>
                                                    <option value="to_target">{t('trim_to_target')}</option>
                                                </select>
                                            </div>
                                            <div className="form-group">
                                                <label className="form-label" htmlFor="setting-estimation_window">{t('estimation_window')}</label>
                                                <input id="setting-estimation_window" className="form-input" type="number" step="1" min="6" value={estimationWindow} onChange={e => { setEstimationWindow(e.target.value); localStorage.setItem('estimationWindow', e.target.value); }} />
                                            </div>
                                            <div className="form-group">
                                                <label className="checkbox-label">
                                                    <input type="checkbox" checked={enableCvarConstraint} onChange={e => { setEnableCvarConstraint(e.target.checked); localStorage.setItem('enableCvarConstraint', JSON.stringify(e.target.checked)); }} />
                                                    <span>{t('enable_cvar_constraint')}</span>
                                                </label>
                                                {enableCvarConstraint && (
                                                    <div className="settings-inline-mini">
                                                        <label>{t('cvar_confidence')}<input className="form-input" type="number" step="1" min="51" max="99.8" value={cvarConfidence} onChange={e => { setCvarConfidence(e.target.value); localStorage.setItem('cvarConfidence', e.target.value); }} /></label>
                                                        <label>{t('cvar_limit')}<input className="form-input" type="number" step="0.5" min="0.1" max="99" value={cvarLimit} onChange={e => { setCvarLimit(e.target.value); localStorage.setItem('cvarLimit', e.target.value); }} /></label>
                                                        <label>{t('risk_horizon_days')}<input className="form-input" type="number" step="1" min="5" max="63" value={riskHorizonDays} onChange={e => { setRiskHorizonDays(e.target.value); localStorage.setItem('riskHorizonDays', e.target.value); }} /></label>
                                                    </div>
                                                )}
                                            </div>
                                            <div className="form-group">
                                                <label className="checkbox-label">
                                                    <input type="checkbox" checked={enableDrawdownConstraint} onChange={e => { setEnableDrawdownConstraint(e.target.checked); localStorage.setItem('enableDrawdownConstraint', JSON.stringify(e.target.checked)); }} />
                                                    <span>{t('enable_drawdown_constraint')}</span>
                                                </label>
                                                {enableDrawdownConstraint && (
                                                    <label className="form-label">{t('max_drawdown_limit')}
                                                        <input className="form-input" type="number" step="1" min="1" max="99" value={maxDrawdownLimit} onChange={e => { setMaxDrawdownLimit(e.target.value); localStorage.setItem('maxDrawdownLimit', e.target.value); }} />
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
                        <button type="button" className="btn btn-primary btn-lg" onClick={onNextStep}>
                            {t('monthly_next_holdings')}
                            <ArrowRight size={17} aria-hidden="true" />
                        </button>
                    </div>
                </div>
                {importModal}
            </section>
        );
    }

    const holdingInputCodes = [...new Set([
        ...fundCodes, ...Object.keys(selectedPoint?.weights || {}), ...Object.keys(initialHoldings)
    ])];
    const legacyCodes = holdingInputCodes.filter(code => !fundCodes.includes(code));
    const prioritizedCodes = holdingInputCodes.filter(code =>
        !fundCodes.includes(code)
        || (selectedPoint?.weights?.[code] || 0) > 1e-12
        || (parseFloat(initialHoldings[code]) || 0) > 0
    );
    const activeCodes = prioritizedCodes.length > 0 ? prioritizedCodes : holdingInputCodes;
    const inactiveCodes = holdingInputCodes.filter(code => !activeCodes.includes(code));

    return (
        <section id="step-holdings" className="workspace-section" aria-labelledby="monthly-step2-heading" tabIndex={-1}>
            <div className="dashboard-card wizard-card">
                <div className="holdings-step-head">
                    <div>
                        <h3 id="monthly-step2-heading" className="card-title">{t('monthly_step2_label')}</h3>
                        <p className="panel-copy">{t('monthly_step2_intro')}</p>
                    </div>
                    {handleApplyHoldingsImport && (
                        <button
                            type="button"
                            className="btn btn-secondary"
                            onClick={() => setImportOpen(true)}
                        >
                            <FileSpreadsheet size={15} aria-hidden="true" />
                            <span>{t('import_open_cta')}</span>
                        </button>
                    )}
                </div>

                {importNotice && (
                    <div role="status" className="inline-alert inline-alert-success">{importNotice}</div>
                )}

                {legacyCodes.length > 0 && (
                    <div role="alert" className="inline-alert inline-alert-warning">
                        {t('monthly_holdings_legacy_alert').replace('{count}', legacyCodes.length)}
                    </div>
                )}

                <div className="holdings-card-list">
                    {activeCodes.map(code => (
                        <HoldingRow
                            key={code}
                            code={code}
                            fundCodes={fundCodes}
                            fundNames={fundNames}
                            analysisResult={analysisResult}
                            fundAssetCategories={fundAssetCategories}
                            selectedPoint={selectedPoint}
                            initialHoldings={initialHoldings}
                            handleHoldingChange={handleHoldingChange}
                            handleClearStoredHolding={handleClearStoredHolding}
                            t={t}
                        />
                    ))}
                </div>

                {inactiveCodes.length > 0 && (
                    <details className="workbench-drawer">
                        <summary>
                            <span>{t('monthly_holdings_other_toggle').replace('{count}', inactiveCodes.length)}</span>
                        </summary>
                        <div className="drawer-content holdings-card-list">
                            {inactiveCodes.map(code => (
                                <HoldingRow
                                    key={code}
                                    code={code}
                                    fundCodes={fundCodes}
                                    fundNames={fundNames}
                                    analysisResult={analysisResult}
                                    fundAssetCategories={fundAssetCategories}
                                    selectedPoint={selectedPoint}
                                    initialHoldings={initialHoldings}
                                    handleHoldingChange={handleHoldingChange}
                                    handleClearStoredHolding={handleClearStoredHolding}
                                    t={t}
                                />
                            ))}
                        </div>
                    </details>
                )}

                <p className="ledger-meta-note">{t('monthly_holdings_empty_hint')}</p>
                {budgetError && <div role="alert" className="inline-alert inline-alert-danger">{budgetError}</div>}

                <div className="wizard-footer-nav">
                    <button type="button" className="btn btn-secondary" onClick={onPrevStep}>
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
