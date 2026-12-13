import React, { useCallback, useState } from 'react';
import AgentDrawer from './components/agent/AgentDrawer';
import HomeLedger from './components/HomeLedger';
import MonthlyWizard from './components/MonthlyWizard';
import GoalWizard from './components/GoalWizard';
import ResearchHub from './components/ResearchHub';
import { useLanguage } from './LanguageContext';
import { useWorkbenchState } from './hooks/useWorkbenchState';

function PortfolioOptimizer({ onProgressChange, activeView: externalView, navTransition: externalNav, onViewChange }) {
    const { t, language } = useLanguage();
    const state = useWorkbenchState({ t, language, onProgressChange, externalView, externalNav, onViewChange });
    const [agentTrigger, setAgentTrigger] = useState(null);
    const [briefedHash, setBriefedHash] = useState(null);
    const handleAskAgent = useCallback(trigger => {
        if (trigger) setAgentTrigger({ ...trigger, _nonce: Date.now() });
    }, []);
    const clearAgentTrigger = useCallback(() => setAgentTrigger(null), []);
    const workbenchSnapshot = {
        activeView: state.activeView,
        monthlyStep: state.monthlyStep,
        goalStep: state.goalStep,
        fundCodes: state.fundCodes,
        fundNames: state.fundNames,
        fundAssetCategories: state.fundAssetCategories,
        fundSubstituteFor: state.fundSubstituteFor,
        confirmedPoint: state.confirmedPoint,
        incompatibility: state.incompatibility,
        analysisResult: state.analysisResult,
        strategyResult: state.strategyResult,
        recommendationResult: state.recommendationResult,
        submittedPlan: state.submittedPlan,
        binding: state.agentBinding,
        planInputs: state.planInputs,
        isCurrentPlan: state.isCurrentPlan,
        targetPreview: state.targetPreview,
        monthlyInvestment: state.monthlyInvestment,
        currentCash: state.currentCash,
        availableCash: state.settings.availableCash,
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
        mode === 'initial' ? 'is-stage-initial' : '',
        mode === 'vt' ? 'is-stage-vt' : '',
        mode === 'fallback' && direction !== 'none' ? `is-fallback-${direction}` : ''
    ].filter(Boolean).join(' ');

    return (
        <div className="portfolio-optimizer">
            <AgentDrawer
                workbench={workbenchSnapshot}
                pendingTrigger={agentTrigger}
                onTriggerConsumed={clearAgentTrigger}
                onBriefStateChange={setBriefedHash}
            />

            <div key={state.activeView} className={stageClass}>
                {state.activeView === 'home' && (
                    <HomeLedger
                        fundCodes={state.fundCodes}
                        fundAssetCategories={state.fundAssetCategories}
                        confirmedPoint={state.confirmedPoint}
                        selectedPoint={state.selectedPoint}
                        hasConfirmedTarget={state.hasConfirmedTarget}
                        hasTarget={state.hasTarget}
                        incompatibility={state.incompatibility}
                        initialHoldings={state.initialHoldings}
                        currentCash={state.currentCash}
                        hasRecommendation={state.hasRecommendation}
                        workbench={workbenchSnapshot}
                        onAskAgent={handleAskAgent}
                        onOpenMonthly={state.openMonthly}
                        onOpenGoal={state.openGoal}
                    />
                )}

                {state.activeView === 'monthly' && (
                    <MonthlyWizard
                        monthlyStep={state.monthlyStep}
                        setMonthlyStep={state.setMonthlyStep}
                        hasTarget={state.hasTarget}
                        hasConfirmedTarget={state.hasConfirmedTarget}
                        analysisResult={state.analysisResult}
                        selectedPoint={state.selectedPoint}
                        fundCodes={state.fundCodes}
                        fundNames={state.fundNames}
                        fundAssetCategories={state.fundAssetCategories}
                        initialHoldings={state.initialHoldings}
                        currentCash={state.currentCash}
                        setCurrentCash={state.setCurrentCash}
                        monthlyInvestment={state.monthlyInvestment}
                        setMonthlyInvestment={state.setMonthlyInvestment}
                        handleHoldingChange={state.handleHoldingChange}
                        handleClearStoredHolding={state.handleClearStoredHolding}
                        handleApplyHoldingsImport={state.handleApplyHoldingsImport}
                        settings={state.settings}
                        handleStrategySubmit={state.handleStrategySubmit}
                        loading={state.loading}
                        budgetError={state.budgetError}
                        error={state.error}
                        submittedPlan={state.submittedPlan}
                        isCurrentPlan={state.isCurrentPlan}
                        hasRecommendation={state.hasRecommendation}
                        recommendationResult={state.recommendationResult}
                        hasBriefForCurrentPlan={hasBriefForCurrentPlan}
                        onAskAgent={handleAskAgent}
                        checkedActions={state.checkedActions}
                        toggleActionChecked={state.toggleActionChecked}
                        onExport={state.handleExport}
                        onBackHome={state.openHome}
                        onOpenGoal={state.openGoal}
                    />
                )}

                {state.activeView === 'goal' && (
                    <GoalWizard
                        goalStep={state.goalStep}
                        setGoalStep={state.setGoalStep}
                        fundCodes={state.fundCodes}
                        fundNames={state.fundNames}
                        fundFees={state.fundFees}
                        fundBuyFees={state.fundBuyFees}
                        fundSellFees={state.fundSellFees}
                        fundAssetCategories={state.fundAssetCategories}
                        fundSubstituteFor={state.fundSubstituteFor}
                        fundHistoryProxies={state.fundHistoryProxies}
                        fundInvestmentLimits={state.fundInvestmentLimits}
                        startDate={state.startDate}
                        endDate={state.endDate}
                        analysisResult={state.analysisResult}
                        pendingHistoryCheck={state.pendingHistoryCheck}
                        onApplyHistoryProxiesBatch={state.onApplyHistoryProxiesBatch}
                        onSkipHistoryProxyPrecheck={state.onSkipHistoryProxyPrecheck}
                        selectedPoint={state.selectedPoint}
                        confirmedPoint={state.confirmedPoint}
                        incompatibility={state.incompatibility}
                        hasReview={state.hasReview}
                        hasConfirmedTarget={state.hasConfirmedTarget}
                        previousTarget={state.previousTarget}
                        targetPreview={state.targetPreview}
                        targetNotice={state.targetNotice}
                        canUndoTarget={state.canUndoTarget}
                        historyActions={state.historyActions}
                        loading={state.loading}
                        error={state.error}
                        onAdd={state.handleAddFundCode}
                        onRemove={state.handleRemoveAsset}
                        onCategoryChange={state.handleAssetCategoryChange}
                        onSubstituteChange={state.handleSubstituteForChange}
                        onBuyFeeChange={state.handleBuyFeeChange}
                        onSellFeeChange={state.handleSellFeeChange}
                        onFeeChange={state.handleFeeChange}
                        onLimitChange={state.handleInvestmentLimitChange}
                        onDateChange={state.updateBacktestDate}
                        onRemoveHistoryProxy={state.onRemoveHistoryProxy}
                        onAnalysisSubmit={state.handleAnalysisSubmit}
                        previewTarget={state.previewTarget}
                        confirmTargetChange={state.confirmTargetChange}
                        cancelPreview={() => state.setTargetPreview(null)}
                        onBackHome={state.openHome}
                        onOpenMonthly={state.openMonthly}
                        onOpenResearch={state.openResearch}
                    />
                )}

                {state.activeView === 'research' && (
                    <ResearchHub
                        hasTarget={state.hasTarget}
                        hasAssets={state.hasAssets}
                        analysisResult={state.analysisResult}
                        strategyResult={state.strategyResult}
                        planInputs={state.planInputs}
                        fundNames={state.fundNames}
                        historyActions={state.historyActions}
                        loading={state.loading}
                        error={state.error}
                        onRunBacktest={state.handleRunBacktest}
                        onRunAnalysis={state.handleAnalysisSubmit}
                        onBackHome={state.openHome}
                        onOpenGoal={state.openGoal}
                    />
                )}
            </div>
        </div>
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
