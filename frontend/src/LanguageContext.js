import React, { createContext, useContext, useState, useEffect } from 'react';
import { translations } from './i18n/translations';
import { agentTranslations } from './i18n/agentTranslations';
import { strategyTranslations } from './i18n/strategyTranslations';
import { ledgerTranslations } from './i18n/ledgerTranslations';
import { importTranslations } from './i18n/importTranslations';

const LanguageContext = createContext();

export const useLanguage = () => useContext(LanguageContext);

export const LanguageProvider = ({ children }) => {
    const [language, setLanguage] = useState(() => {
        const saved = localStorage.getItem('appLanguage');
        return saved === 'en' ? 'en' : 'zh';
    });

    useEffect(() => {
        localStorage.setItem('appLanguage', language);
        document.documentElement.lang = language === 'zh' ? 'zh-CN' : 'en';
    }, [language]);

    const t = (key) => {
        return importTranslations[language][key] || ledgerTranslations[language][key] || strategyTranslations[language][key] || agentTranslations[language][key] || translations[language][key] || key;
    };

    const toggleLanguage = () => {
        setLanguage(prev => prev === 'zh' ? 'en' : 'zh');
    };

    return (
        <LanguageContext.Provider value={{ language, setLanguage, toggleLanguage, t }}>
            {children}
        </LanguageContext.Provider>
    );
};
