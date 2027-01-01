import React from 'react';
import { RefreshCw } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { useWorkbench } from '../hooks/useWorkbenchState';
import { LoadingPanel, WizardShell } from './ui';
import HoldingsBudgetSection from './HoldingsBudgetSection';
import MonthlyRecommendation from '../MonthlyRecommendation';

const MONTHLY_STEPS = [[1, 'monthly_step1_label'], [2, 'monthly_step2_label'], [3, 'monthly_step3_label']];

export default function MonthlyWizard() {
    const { t } = useLanguage();
    const {
        monthlyStep, setMonthlyStep, hasTarget, loading, error, submittedPlan, isCurrentPlan,
        hasRecommendation, recommendationResult, hasBriefForCurrentPlan, onAskAgent,
        checkedActions, toggleActionChecked, handleStrategySubmit, handleExport, openHome, openGoal
    } = useWorkbench();
    const canOpenStep3 = Boolean(hasRecommendation || submittedPlan || loading.recommendation);

    return (
        <WizardShell
            headingId="monthly-wizard-heading"
            titleKey="monthly_title"
            steps={MONTHLY_STEPS}
            activeStep={monthlyStep}
            stageKey={hasTarget ? monthlyStep : 'no-target'}
            stepForDir={hasTarget ? monthlyStep : 0}
            isStepDone={(step, active) => step < monthlyStep || (step === 3 && hasRecommendation && !active)}
            isStepDisabled={step => !hasTarget || (step === 3 && !canOpenStep3)}
            onStep={setMonthlyStep}
            onBackHome={openHome}
            error={error}
        >
            {!hasTarget ? (
                <div className="dashboard-card research-empty-card">
                    <p>{t('home_target_incompatible_notice')}</p>
                    <button type="button" className="btn btn-primary" onClick={() => openGoal(1)}>
                        {t('home_start_setup_cta')}
                    </button>
                </div>
            ) : monthlyStep === 1 || monthlyStep === 2 ? (
                <HoldingsBudgetSection step={monthlyStep} />
            ) : (
                <div className="wizard-step-body">
                    {submittedPlan && !isCurrentPlan && (
                        <div className="stale-plan-banner" role="status">
                            <p>{t('monthly_stale_banner')}</p>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={loading.recommendation}
                                aria-busy={loading.recommendation}
                                onClick={handleStrategySubmit}
                            >
                                <RefreshCw size={15} aria-hidden="true" />
                                {t('monthly_stale_cta')}
                            </button>
                        </div>
                    )}
                    {isCurrentPlan && loading.recommendation && (
                        <LoadingPanel label={t('workbench_loading_recommendation')} />
                    )}
                    {hasRecommendation && (
                        <MonthlyRecommendation
                            recommendationResult={recommendationResult}
                            checkedActions={checkedActions}
                            onToggleChecked={toggleActionChecked}
                            onExport={handleExport}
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
        </WizardShell>
    );
}
