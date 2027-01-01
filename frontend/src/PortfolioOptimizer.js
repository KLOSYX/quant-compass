import React, { useCallback, useState } from 'react';
import AgentDrawer from './components/agent/AgentDrawer';
import HomeLedger from './components/HomeLedger';
import MonthlyWizard from './components/MonthlyWizard';
import GoalWizard from './components/GoalWizard';
import ResearchHub from './components/ResearchHub';
import { useLanguage } from './LanguageContext';
import { WorkbenchContext, useWorkbenchState } from './hooks/useWorkbenchState';

const VIEWS = {
    home: HomeLedger,
    monthly: MonthlyWizard,
    goal: GoalWizard,
    research: ResearchHub
};

function PortfolioOptimizer({ onProgressChange, activeView: externalView, navTransition: externalNav, onViewChange }) {
    const { t, language } = useLanguage();
    const state = useWorkbenchState({ t, language, onProgressChange, externalView, externalNav, onViewChange });
    const [agentTrigger, setAgentTrigger] = useState(null);
    const [briefedHash, setBriefedHash] = useState(null);
    const onAskAgent = useCallback(trigger => {
        if (trigger) setAgentTrigger({ ...trigger, _nonce: Date.now() });
    }, []);
    const clearAgentTrigger = useCallback(() => setAgentTrigger(null), []);

    const workbenchSnapshot = {
        activeView: state.activeView, monthlyStep: state.monthlyStep, goalStep: state.goalStep,
        fundCodes: state.fundCodes, fundNames: state.fundNames,
        fundAssetCategories: state.fundAssetCategories, fundSubstituteFor: state.fundSubstituteFor,
        confirmedPoint: state.confirmedPoint, incompatibility: state.incompatibility,
        analysisResult: state.analysisResult, strategyResult: state.strategyResult,
        recommendationResult: state.recommendationResult, submittedPlan: state.submittedPlan,
        binding: state.agentBinding, planInputs: state.planInputs, isCurrentPlan: state.isCurrentPlan,
        targetPreview: state.targetPreview, monthlyInvestment: state.monthlyInvestment,
        currentCash: state.currentCash, availableCash: state.settings.availableCash,
        minimumCashReserve: state.settings.minimumCashReserve
    };
    const hasBriefForCurrentPlan = Boolean(
        state.isCurrentPlan
        && state.recommendationResult?.decision_hash
        && briefedHash === state.recommendationResult.decision_hash
    );

    const { mode, direction } = state.navTransition || { mode: 'initial', direction: 'none' };
    const stageClass = [
        'workbench-stage',
        mode === 'initial' && 'is-stage-initial',
        mode === 'vt' && 'is-stage-vt',
        mode === 'fallback' && direction !== 'none' && `is-fallback-${direction}`
    ].filter(Boolean).join(' ');
    const ActiveView = VIEWS[state.activeView];

    return (
        <WorkbenchContext.Provider value={{ ...state, workbenchSnapshot, hasBriefForCurrentPlan, onAskAgent }}>
            <div className="portfolio-optimizer">
                <AgentDrawer
                    workbench={workbenchSnapshot}
                    pendingTrigger={agentTrigger}
                    onTriggerConsumed={clearAgentTrigger}
                    onBriefStateChange={setBriefedHash}
                />
                <div key={state.activeView} className={stageClass}>
                    {ActiveView && <ActiveView />}
                </div>
            </div>
        </WorkbenchContext.Provider>
    );
}

export default PortfolioOptimizer;
export {
    sanitizeLegacyHoldings,
    buildAssetCategoriesPayload,
    buildSubstituteForPayload,
    getRecommendedFrontierPoint,
    getRecommendationEvidence
} from './portfolioViewUtils';
