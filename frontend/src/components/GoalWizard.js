import React, { useEffect, useRef } from 'react';
import { ArrowLeft, Check } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { prefersReducedMotion, useStepDirection } from '../utils/viewTransition';
import AssetSetupSection from './AssetSetupSection';
import FrontierSection from './FrontierSection';

const GOAL_STEPS = [
    [1, 'goal_step1_label'],
    [2, 'goal_step2_label']
];

export default function GoalWizard({
    goalStep,
    setGoalStep,
    fundCodes,
    fundNames,
    fundFees,
    fundBuyFees,
    fundSellFees,
    fundAssetCategories,
    fundSubstituteFor,
    fundHistoryProxies,
    fundInvestmentLimits,
    startDate,
    endDate,
    analysisResult,
    pendingHistoryCheck,
    onApplyHistoryProxiesBatch,
    onSkipHistoryProxyPrecheck,
    selectedPoint,
    confirmedPoint,
    incompatibility,
    hasReview,
    hasConfirmedTarget,
    previousTarget,
    targetPreview,
    targetNotice,
    canUndoTarget,
    historyActions,
    loading,
    error,
    onAdd,
    onRemove,
    onCategoryChange,
    onSubstituteChange,
    onBuyFeeChange,
    onSellFeeChange,
    onFeeChange,
    onLimitChange,
    onDateChange,
    onRemoveHistoryProxy,
    onAnalysisSubmit,
    previewTarget,
    confirmTargetChange,
    cancelPreview,
    onBackHome,
    onOpenMonthly,
    onOpenResearch
}) {
    const { t } = useLanguage();
    const canOpenStep2 = Boolean(hasReview || loading.analysis);
    const stepDir = useStepDirection(goalStep);
    const prevStepRef = useRef(goalStep);

    useEffect(() => {
        if (prevStepRef.current !== goalStep) {
            prevStepRef.current = goalStep;
            if (typeof window !== 'undefined' && window.scrollY > 120) {
                try {
                    window.scrollTo?.({ top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
                } catch {
                    // Ignore unimplemented scrollTo in test environments.
                }
            }
        }
    }, [goalStep]);

    return (
        <section className="wizard-shell" aria-labelledby="goal-wizard-heading">
            <div className="wizard-top-bar">
                <button type="button" className="text-link-btn" onClick={onBackHome}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    {t('nav_back_home')}
                </button>
            </div>

            <div className="wizard-header">
                <h2 id="goal-wizard-heading">{t('goal_title')}</h2>
                <nav className="wizard-stepper" aria-label={t('goal_title')}>
                    <ol>
                        {GOAL_STEPS.map(([step, labelKey]) => {
                            const active = goalStep === step;
                            const done = step === 1 && goalStep === 2 && fundCodes.length > 0;
                            const disabled = step === 2 && !canOpenStep2;
                            return (
                                <li key={step}>
                                    <button
                                        type="button"
                                        className={`stepper-btn${active ? ' is-active' : ''}${done ? ' is-done' : ''}`}
                                        aria-current={active ? 'step' : undefined}
                                        disabled={disabled}
                                        onClick={() => setGoalStep(step)}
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

            <div key={goalStep} className={`wizard-step-stage is-step-${stepDir}`}>
                {goalStep === 1 ? (
                    <AssetSetupSection
                        fundCodes={fundCodes}
                        fundNames={fundNames}
                        fundFees={fundFees}
                        fundBuyFees={fundBuyFees}
                        fundSellFees={fundSellFees}
                        fundAssetCategories={fundAssetCategories}
                        fundSubstituteFor={fundSubstituteFor}
                        fundHistoryProxies={fundHistoryProxies}
                        onRemoveHistoryProxy={onRemoveHistoryProxy}
                        fundInvestmentLimits={fundInvestmentLimits}
                        startDate={startDate}
                        endDate={endDate}
                        onAdd={onAdd}
                        onRemove={onRemove}
                        onCategoryChange={onCategoryChange}
                        onSubstituteChange={onSubstituteChange}
                        onBuyFeeChange={onBuyFeeChange}
                        onSellFeeChange={onSellFeeChange}
                        onFeeChange={onFeeChange}
                        onLimitChange={onLimitChange}
                        onDateChange={onDateChange}
                        onSubmit={onAnalysisSubmit}
                        onGoToStep2={canOpenStep2 ? () => setGoalStep(2) : null}
                        pendingHistoryCheck={pendingHistoryCheck}
                        onApplyHistoryProxiesBatch={onApplyHistoryProxiesBatch}
                        onSkipHistoryProxyPrecheck={onSkipHistoryProxyPrecheck}
                        loading={loading.analysis}
                    />
                ) : (
                    <div className="wizard-step-body">
                        {loading.analysis && (
                            <div className="loading-panel" role="progressbar" aria-label={t('workbench_loading_analysis')}>
                                <span>{t('workbench_loading_analysis')}</span>
                                <div aria-hidden="true"><i /><i /><i /></div>
                            </div>
                        )}

                        <FrontierSection
                            analysisResult={analysisResult}
                            selectedPoint={selectedPoint}
                            fundNames={fundNames}
                            fundCodes={fundCodes}
                            fundAssetCategories={fundAssetCategories}
                            incompatible={confirmedPoint ? incompatibility : ''}
                            onReview={onAnalysisSubmit}
                            onSubstituteChange={historyActions.onSubstituteChange}
                            substitutes={fundSubstituteFor}
                            historyActions={historyActions}
                            loading={loading}
                            previousTarget={previousTarget}
                            targetPreview={targetPreview}
                            targetNotice={targetNotice}
                            previewTarget={previewTarget}
                            confirmTargetChange={confirmTargetChange}
                            hasConfirmedTarget={hasConfirmedTarget}
                            cancelPreview={cancelPreview}
                            canUndoTarget={canUndoTarget}
                            onOpenMonthly={onOpenMonthly}
                            onOpenResearch={onOpenResearch}
                        />

                        <div className="wizard-footer-nav">
                            <button type="button" className="btn btn-secondary" onClick={() => setGoalStep(1)}>
                                {t('monthly_prev_step')}
                            </button>
                        </div>
                    </div>
                )}
            </div>
        </section>
    );
}
