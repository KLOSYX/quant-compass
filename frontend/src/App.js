import React, { useState } from 'react';
import { BarChart3, Compass, Globe } from 'lucide-react';
import './App.css';
import PortfolioOptimizer from './PortfolioOptimizer';
import { useLanguage } from './LanguageContext';

export default function App() {
    const [activeView, setActiveView] = useState('home');
    const { language, toggleLanguage, t } = useLanguage();

    return (
        <div className="app-container">
            <a className="skip-link" href="#main-content">{t('workbench_skip')}</a>
            <header className="app-header">
                <button
                    type="button"
                    className="brand-section brand-home-btn"
                    onClick={() => setActiveView('home')}
                    aria-label={t('brand_home_aria')}
                >
                    <span className="brand-mark"><Compass size={20} aria-hidden="true" /></span>
                    <h1 className="brand-title">{t('brand')}</h1>
                </button>
                <div className="header-actions">
                    <button
                        type="button"
                        className={`header-subtle-btn${activeView === 'research' ? ' is-active' : ''}`}
                        onClick={() => setActiveView(activeView === 'research' ? 'home' : 'research')}
                    >
                        <BarChart3 size={15} aria-hidden="true" />
                        <span>{t('nav_research_hub')}</span>
                    </button>
                    <button
                        type="button"
                        className="language-button"
                        onClick={toggleLanguage}
                        aria-label={t('toggle_language')}
                    >
                        <Globe size={15} aria-hidden="true" />
                        <span lang={language === 'zh' ? 'en' : 'zh-CN'}>{language === 'zh' ? 'English' : '中文'}</span>
                    </button>
                </div>
            </header>

            <main id="main-content" className="app-main-shell" tabIndex={-1}>
                <PortfolioOptimizer activeView={activeView} onViewChange={setActiveView} />
            </main>
        </div>
    );
}
