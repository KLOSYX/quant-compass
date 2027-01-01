import React from 'react';
import { useLanguage } from '../LanguageContext';
import { useWorkbench } from '../hooks/useWorkbenchState';
import { LoadingPanel, WizardShell } from './ui';
import AssetSetupSection from './AssetSetupSection';
import FrontierSection from './FrontierSection';

const GOAL_STEPS = [[1, 'goal_step1_label'], [2, 'goal_step2_label']];

export default function GoalWizard() {
    const { t } = useLanguage();
    const { goalStep, setGoalStep, fundCodes, hasReview, loading, error, openHome } = useWorkbench();
    const canOpenStep2 = Boolean(hasReview || loading.analysis);

    return (
        <WizardShell
            headingId="goal-wizard-heading"
            titleKey="goal_title"
            steps={GOAL_STEPS}
            activeStep={goalStep}
            isStepDone={step => step === 1 && goalStep === 2 && fundCodes.length > 0}
            isStepDisabled={step => step === 2 && !canOpenStep2}
            onStep={setGoalStep}
            onBackHome={openHome}
            error={error}
        >
            {goalStep === 1 ? (
                <AssetSetupSection canOpenStep2={canOpenStep2} />
            ) : (
                <div className="wizard-step-body">
                    {loading.analysis && <LoadingPanel label={t('workbench_loading_analysis')} />}
                    <FrontierSection />
                    <div className="wizard-footer-nav">
                        <button type="button" className="btn btn-secondary" onClick={() => setGoalStep(1)}>
                            {t('monthly_prev_step')}
                        </button>
                    </div>
                </div>
            )}
        </WizardShell>
    );
}
