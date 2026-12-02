import React, { useState } from 'react';
import { BarChart3, Check, ClipboardCheck, Compass, Globe, SlidersHorizontal, Wallet } from 'lucide-react';
import './App.css';
import PortfolioOptimizer from './PortfolioOptimizer';
import { useLanguage } from './LanguageContext';

const steps = [
    ['step-assets', 'workflow_assets', Wallet],
    ['step-frontier', 'workflow_frontier', BarChart3],
    ['step-holdings', 'workflow_budget', SlidersHorizontal],
    ['step-recommendation', 'workflow_recommendation', ClipboardCheck]
];

function jumpToStep(id) {
    const section = document.getElementById(id);
    section?.focus({ preventScroll: true });
    section?.scrollIntoView({ block: 'start' });
}

function WorkflowRail({ progress, t }) {
    const { hasAssets, hasReview, hasTarget, hasConfirmedTarget, hasRecommendation } = progress;
    const activeStep = hasRecommendation ? 3 : hasTarget ? 2 : hasReview && hasAssets ? 1 : 0;
    const available = [true, hasReview, hasTarget, hasRecommendation];
    const completed = [hasAssets && hasReview, hasConfirmedTarget, hasRecommendation, false];

    return (
        <nav className="workflow-rail" aria-label={t('workflow_label')}>
            <ol>
                {steps.map(([id, label, Icon], index) => {
                    const active = index === activeStep;
                    const status = active ? 'active' : completed[index] ? 'completed' : 'pending';
                    return (
                        <li key={id}>
                            <button type="button" className={`workflow-node ${status}`} aria-current={active ? 'step' : undefined}
                                aria-controls={available[index] ? id : undefined} disabled={!available[index]} onClick={() => jumpToStep(id)}>
                                <span className="workflow-icon">{completed[index] ? <Check size={16} /> : <Icon size={16} />}</span>
                                <span className="workflow-label">{t(label)}</span>
                                {completed[index] && <span className="sr-only">{t('workbench_step_complete')}</span>}
                            </button>
                        </li>
                    );
                })}
            </ol>
        </nav>
    );
}

export default function App() {
    const [progress, setProgress] = useState({});
    const { language, toggleLanguage, t } = useLanguage();

    return (
        <div className="app-container">
            <a className="skip-link" href="#step-assets">{t('workbench_skip')}</a>
            <header className="app-header">
                <div className="brand-section">
                    <span className="brand-mark"><Compass size={24} aria-hidden="true" /></span>
                    <h1 className="brand-title">{t('brand')}</h1>
                </div>
                <button type="button" className="language-button" onClick={toggleLanguage} aria-label={t('toggle_language')}>
                    <Globe size={16} aria-hidden="true" />
                    <span lang={language === 'zh' ? 'en' : 'zh-CN'}>{language === 'zh' ? 'English' : '中文'}</span>
                </button>
            </header>

            <main className="app-main-shell">
                <div className="workbench-intro">
                    <div>
                        <h2>{t('workbench_title')}</h2>
                        <p className="intro-copy">{t('workbench_subtitle')}</p>
                    </div>
                    <button type="button" className="nav-tab" onClick={() => jumpToStep('step-assets')}>
                        <Wallet size={16} aria-hidden="true" />{t('nav_portfolio')}
                    </button>
                </div>
                <WorkflowRail progress={progress} t={t} />
                <PortfolioOptimizer onProgressChange={setProgress} />
            </main>
        </div>
    );
}
