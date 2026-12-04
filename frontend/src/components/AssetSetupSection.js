import React, { useState } from 'react';
import { ArrowRight, Calendar, FolderPlus, Plus, Wallet, X } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { ASSET_CATEGORY_OPTIONS, getISODate } from '../portfolioViewUtils';

const PRESETS = [
    [1, 'last_1_year'],
    [3, 'last_3_years'],
    [5, 'last_5_years']
];
const ASSET_HEADERS = [
    'header_fund', 'header_asset_category', 'header_substitute_for',
    'header_buy', 'header_sell', 'header_manage', 'header_daily_limit', 'header_monthly_limit'
];
const FEE_FIELDS = [
    ['header_buy', '0.15'],
    ['header_sell', '0.5'],
    ['header_manage', '0.6']
];
const LIMIT_FIELDS = [
    ['header_daily_limit', 'daily_limit'],
    ['header_monthly_limit', 'monthly_limit']
];

function dateRange(years) {
    const end = new Date();
    const start = new Date(end);
    start.setFullYear(start.getFullYear() - years);
    return [getISODate(start), getISODate(end)];
}

function AssetRow({
    code, fundCodes, fundNames, category, substitutes, fees, feeHandlers, limits,
    onCategoryChange, onSubstituteChange, onLimitChange, onRemove, historyProxy, onRemoveHistoryProxy
}) {
    const { t } = useLanguage();
    const fundName = fundNames[code];
    const primaryLocked = Object.values(substitutes).includes(code);
    return (
        <div className="asset-item-row">
            <span className="asset-name" title={fundName || code}>
                <span className="asset-name-label">{fundName || t('fund_name_loading')}</span>
                <span className="asset-code">{code}</span>
                {historyProxy && <span className="history-badge">{t('history_proxy')} · {historyProxy.proxy_code}
                    <button type="button" className="icon-btn" aria-label={`${t('history_remove')} · ${code}`}
                        onClick={() => onRemoveHistoryProxy(code)}><X size={13} /></button>
                </span>}
            </span>
            <label className="asset-field">
                <span className="asset-mobile-label">{t('header_asset_category')}</span>
                <select className="asset-input-small" value={category} onChange={event => onCategoryChange(code, event.target.value)}>
                    {ASSET_CATEGORY_OPTIONS.map(option => (
                        <option key={option} value={option}>{t(`asset_category_${option}`)}</option>
                    ))}
                </select>
            </label>
            <label className="asset-field">
                <span className="asset-mobile-label">{t('header_substitute_for')}</span>
                <select className="asset-input-small" value={substitutes[code] || ''}
                    onChange={event => onSubstituteChange(code, event.target.value)}
                    disabled={primaryLocked}
                    title={t(primaryLocked ? 'substitute_primary_locked' : 'substitute_for_help')}>
                    <option value="">{t('substitute_none')}</option>
                    {fundCodes.filter(primary => primary !== code && !substitutes[primary]).map(primary => (
                        <option key={primary} value={primary}>{fundNames[primary] || primary}</option>
                    ))}
                </select>
            </label>
            {FEE_FIELDS.map(([label, placeholder], index) => (
                <label className="asset-field" key={label}>
                    <span className="asset-mobile-label">{t(label)}</span>
                    <input type="number" step="0.01" className="asset-input-small" value={fees[index] ?? ''}
                        onChange={event => feeHandlers[index](code, event.target.value)} placeholder={placeholder} />
                </label>
            ))}
            {LIMIT_FIELDS.map(([label, field]) => (
                <label className="asset-field" key={field}>
                    <span className="asset-mobile-label">{t(label)}</span>
                    <input type="number" step="1" min="0" className="asset-input-small" value={limits?.[field] ?? ''}
                        onChange={event => onLimitChange(code, field, event.target.value)} placeholder={t('limit_unlimited')} />
                </label>
            ))}
            <button type="button" className="icon-btn" onClick={() => onRemove(code)}
                aria-label={t('workbench_remove_fund').replace('{fund}', fundName || code)}>
                <X size={16} />
            </button>
        </div>
    );
}

export default function AssetSetupSection({
    fundCodes, fundNames, fundAssetCategories, fundSubstituteFor, fundInvestmentLimits,
    fundFees, fundBuyFees, fundSellFees, startDate, endDate, onDateChange, onAdd, onRemove,
    onCategoryChange, onSubstituteChange, onBuyFeeChange, onSellFeeChange, onFeeChange,
    onLimitChange, onSubmit, loading, fundHistoryProxies = {}, onRemoveHistoryProxy
}) {
    const { t } = useLanguage();
    const [currentInput, setCurrentInput] = useState('');
    const addFund = () => {
        if (onAdd(currentInput.trim())) setCurrentInput('');
    };

    return (
        <section id="step-assets" className="workspace-section" aria-labelledby="assets-heading" tabIndex={-1}>
            <form onSubmit={onSubmit} className="main-form">
                <fieldset disabled={loading} className="asset-config-fields">
                    <div className="dashboard-card assets-pane">
                        <div className="card-header">
                            <h3 id="assets-heading" className="card-title"><Wallet size={20} />{t('asset_config_title')}</h3>
                        </div>
                        <div className="form-group fund-add-field">
                            <label className="form-label" htmlFor="fundCodeInput">{t('add_fund_label')}</label>
                            <div className="inline-actions">
                                <input type="text" id="fundCodeInput" className="form-input" value={currentInput}
                                    onChange={event => setCurrentInput(event.target.value)}
                                    onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); addFund(); } }}
                                    placeholder={t('input_placeholder')} />
                                <button type="button" className="btn btn-secondary" onClick={addFund}>
                                    <Plus size={16} />{t('add_btn')}
                                </button>
                            </div>
                        </div>
                        {fundCodes.length ? (
                            <div className="asset-list-scroll asset-list-stack">
                                <div className="asset-list-header" aria-hidden="true">
                                    {ASSET_HEADERS.map(label => <span key={label}>{t(label)}</span>)}
                                </div>
                                {fundCodes.map(code => (
                                    <AssetRow key={code} code={code} fundCodes={fundCodes} fundNames={fundNames}
                                        category={ASSET_CATEGORY_OPTIONS.includes(fundAssetCategories[code]) ? fundAssetCategories[code] : 'other'}
                                        substitutes={fundSubstituteFor} limits={fundInvestmentLimits[code]}
                                        historyProxy={fundHistoryProxies[code]} onRemoveHistoryProxy={onRemoveHistoryProxy}
                                        fees={[fundBuyFees[code], fundSellFees[code], fundFees[code]]}
                                        feeHandlers={[onBuyFeeChange, onSellFeeChange, onFeeChange]}
                                        onCategoryChange={onCategoryChange} onSubstituteChange={onSubstituteChange}
                                        onLimitChange={onLimitChange} onRemove={onRemove} />
                                ))}
                                <p className="panel-copy">{t('manage_fee_note')}</p>
                            </div>
                        ) : (
                            <div className="asset-empty-state">
                                <span className="empty-state-icon"><FolderPlus aria-hidden="true" size={23} /></span>
                                <div>
                                    <h4>{t('workbench_empty_assets')}</h4>
                                    <p>{t('workbench_empty_assets_help')}</p>
                                </div>
                            </div>
                        )}
                    </div>
                    <div className="dashboard-card backtest-pane">
                        <h4 className="card-title"><Calendar size={18} />{t('backtest_title')}</h4>
                        <div className="date-fields">
                            <label className="form-label">
                                {t('start_date')}
                                <input type="date" className="form-input" value={startDate} onChange={event => onDateChange('startDate', event.target.value)} />
                            </label>
                            <label className="form-label">
                                {t('end_date')}
                                <input type="date" className="form-input" value={endDate} onChange={event => onDateChange('endDate', event.target.value)} />
                            </label>
                        </div>
                        <div className="inline-actions date-presets">
                            {PRESETS.map(([years, label]) => {
                                const [start, end] = dateRange(years);
                                return <button key={years} type="button" className="btn btn-secondary"
                                    aria-pressed={startDate === start && endDate === end}
                                    onClick={() => { onDateChange('startDate', start); onDateChange('endDate', end); }}>
                                    {t(label)}
                                </button>;
                            })}
                        </div>
                        <button type="submit" className="btn btn-primary analyze-button" disabled={loading || fundCodes.length === 0}>
                            {loading ? t('analyzing') : t('analyze_btn')}<ArrowRight size={17} aria-hidden="true" />
                        </button>
                    </div>
                </fieldset>
            </form>
        </section>
    );
}
