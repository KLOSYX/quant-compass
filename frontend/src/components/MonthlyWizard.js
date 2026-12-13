import React, { useEffect, useRef } from 'react';
import { ArrowLeft, Check, RefreshCw } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { prefersReducedMotion, useStepDirection } from '../utils/viewTransition';
import HoldingsBudgetSection from './HoldingsBudgetSection';
import MonthlyRecommendation from '../MonthlyRecommendation';

const MONTHLY_STEPS = [
    [1, 'monthly_step1_label'],
    [2, 'monthly_step2_label'],
    [3, 'monthly_step3_label']
];

export default function MonthlyWizard({
    monthlyStep,
    setMonthlyStep,
    hasTarget,
    hasConfirmedTarget,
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
    settings,
    handleStrategySubmit,
    loading,
    budgetError,
    error,
    submittedPlan,
    isCurrentPlan,
    hasRecommendation,
    recommendationResult,
    hasBriefForCurrentPlan,
    onAskAgent,
    checkedActions,
    toggleActionChecked,
    onExport,
    onBackHome,
    onOpenGoal
}) {
    const { t } = useLanguage();
    const canOpenStep3 = Boolean(hasRecommendation || submittedPlan || loading.recommendation);
    const stepDir = useStepDirection(hasTarget ? monthlyStep : 0);
    const prevStepRef = useRef(monthlyStep);

    useEffect(() => {
        if (prevStepRef.current !== monthlyStep) {
            prevStepRef.current = monthlyStep;
            if (typeof window !== 'undefined' && window.scrollY > 120) {
                try {
                    window.scrollTo?.({ top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
                } catch {
                    // Ignore unimplemented scrollTo in test environments.
                }
            }
        }
    }, [monthlyStep]);

    return (
        <section className="wizard-shell" aria-labelledby="monthly-wizard-heading">
            <div className="wizard-top-bar">
                <button type="button" className="text-link-btn" onClick={onBackHome}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    {t('nav_back_home')}
                </button>
            </div>

            <div className="wizard-header">
                <h2 id="monthly-wizard-heading">{t('monthly_title')}</h2>
                <nav className="wizard-stepper" aria-label={t('monthly_title')}>
                    <ol>
                        {MONTHLY_STEPS.map(([step, labelKey]) => {
                            const active = monthlyStep === step;
                            const done = step < monthlyStep || (step === 3 && hasRecommendation && !active);
                            const disabled = !hasTarget || (step === 3 && !canOpenStep3);
                            return (
                                <li key={step}>
                                    <button
                                        type="button"
                                        className={`stepper-btn${active ? ' is-active' : ''}${done ? ' is-done' : ''}`}
                                        aria-current={active ? 'step' : undefined}
                                        disabled={disabled}
                                        onClick={() => setMonthlyStep(step)}
                                    >
                                        <span className="stepper-dot" aria-hidden="true">
                                            {done ? <Check size={13} aria-hidden="true" /> : step}
                                        </span>
                                        <span>{t(labelKey)}</span>
                                    </button>
                                </li>
                            );
                        })}
                    </ol>
                </nav>
            </div>

            {error && <div role="alert" className="inline-alert inline-alert-danger">{error}</div>}

            <div key={hasTarget ? monthlyStep : 'no-target'} className={`wizard-step-stage is-step-${stepDir}`}>
                {!hasTarget ? (
                    <div className="dashboard-card research-empty-card">
                        <p>{t('home_target_incompatible_notice')}</p>
                        <button type="button" className="btn btn-primary" onClick={() => onOpenGoal(1)}>
                            {t('home_start_setup_cta')}
                        </button>
                    </div>
                ) : monthlyStep === 1 || monthlyStep === 2 ? (
                    <HoldingsBudgetSection
                        step={monthlyStep}
                        onNextStep={() => setMonthlyStep(2)}
                        onPrevStep={() => setMonthlyStep(1)}
                        analysisResult={analysisResult}
                        selectedPoint={selectedPoint}
                        fundCodes={fundCodes}
                        fundNames={fundNames}
                        fundAssetCategories={fundAssetCategories}
                        initialHoldings={initialHoldings}
                        currentCash={currentCash}
                        setCurrentCash={setCurrentCash}
                        monthlyInvestment={monthlyInvestment}
                        setMonthlyInvestment={setMonthlyInvestment}
                        handleHoldingChange={handleHoldingChange}
                        handleClearStoredHolding={handleClearStoredHolding}
                        handleApplyHoldingsImport={handleApplyHoldingsImport}
                        hasConfirmedTarget={hasConfirmedTarget}
                        settings={settings}
                        handleStrategySubmit={handleStrategySubmit}
                        loading={loading}
                        budgetError={budgetError}
                    />
                ) : (
                    <div className="wizard-step-body">
                        {submittedPlan && !isCurrentPlan && (
                            <div className="stale-plan-banner" role="status">
                                <p>{t('monthly_stale_banner')}</p>
                                <button
                                    type="button"
                                    className="btn btn-primary"
                                    disabled={loading.recommendation}
                                    onClick={handleStrategySubmit}
                                >
                                    <RefreshCw size={15} aria-hidden="true" />
                                    {t('monthly_stale_cta')}
                                </button>
                            </div>
                        )}

                        {isCurrentPlan && loading.recommendation && (
                            <div className="loading-panel" role="progressbar" aria-label={t('workbench_loading_recommendation')}>
                                <span>{t('workbench_loading_recommendation')}</span>
                                <div aria-hidden="true"><i /><i /><i /></div>
                            </div>
                        )}

                        {hasRecommendation && (
                            <MonthlyRecommendation
                                recommendationResult={recommendationResult}
                                checkedActions={checkedActions}
                                onToggleChecked={toggleActionChecked}
                                onExport={onExport}
                                hasBriefForCurrentPlan={hasBriefForCurrentPlan}
                                onAskAgent={onAskAgent}
                            />
                        )}

                        {!loading.recommendation && !hasRecommendation && !(submittedPlan && !isCurrentPlan) && (
                            <div className="dashboard-card research-empty-card">
                                <p>{t('monthly_step3_empty')}</p>
                                <button type="button" className="btn btn-primary" onClick={() => setMonthlyStep(1)}>
                                    {t('monthly_step1_label')}
                                </button>
                            </div>
                        )}

                        <div className="wizard-footer-nav">
                            <button type="button" className="btn btn-secondary" onClick={() => setMonthlyStep(2)}>
                                {t('monthly_prev_step')}
                            </button>
                        </div>
                    </div>
                )}
            </div>
        </section>
    );
}
