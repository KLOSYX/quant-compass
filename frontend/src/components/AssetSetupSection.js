import React, { useState } from 'react';
import { ArrowRight, Calendar, ChevronDown, FolderPlus, Plus, SlidersHorizontal, X } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { useWorkbench } from '../hooks/useWorkbenchState';
import { ASSET_CATEGORY_OPTIONS, getISODate } from '../portfolioViewUtils';
import HistoryReview from './HistoryReview';
import HistoryProxyBatchCard from './HistoryProxyBatchCard';

const PRESETS = [[1, 'last_1_year'], [3, 'last_3_years'], [5, 'last_5_years']];
const FEE_FIELDS = [['header_buy', '0.15'], ['header_sell', '0.5'], ['header_manage', '0.6']];
const LIMIT_FIELDS = [['header_daily_limit', 'daily_limit'], ['header_monthly_limit', 'monthly_limit']];

function dateRange(years) {
    const end = new Date();
    const start = new Date(end);
    start.setFullYear(start.getFullYear() - years);
    return [getISODate(start), getISODate(end)];
}

function FundCard({ code, wb, t }) {
    const [expanded, setExpanded] = useState(false);
    const {
        fundCodes, fundNames, loading, fundAssetCategories, fundSubstituteFor: substitutes,
        fundInvestmentLimits, fundHistoryProxies, fundBuyFees, fundSellFees, fundFees,
        handleBuyFeeChange, handleSellFeeChange, handleFeeChange, handleAssetCategoryChange,
        handleSubstituteForChange, handleInvestmentLimitChange, handleRemoveAsset, onRemoveHistoryProxy
    } = wb;
    const fundName = fundNames[code];
    const lookingUp = loading.names?.includes(code);
    const category = ASSET_CATEGORY_OPTIONS.includes(fundAssetCategories[code]) ? fundAssetCategories[code] : 'other';
    const limits = fundInvestmentLimits[code];
    const historyProxy = fundHistoryProxies[code];
    const fees = [fundBuyFees[code], fundSellFees[code], fundFees[code]];
    const feeHandlers = [handleBuyFeeChange, handleSellFeeChange, handleFeeChange];
    const primaryLocked = Object.values(substitutes).includes(code);
    const hasFee = fees.some(value => value !== undefined && value !== '');
    const hasLimit = Boolean(limits?.daily_limit !== '' && limits?.daily_limit !== undefined)
        || Boolean(limits?.monthly_limit !== '' && limits?.monthly_limit !== undefined);
    const subTarget = substitutes[code];

    return (
        <article className="fund-light-card">
            <div className="fund-card-main">
                <div className="fund-card-identity">
                    <div className="fund-card-name-row">
                        <strong title={fundName || code} className={lookingUp ? 'wait-indicator' : undefined}>
                            {fundName || (lookingUp ? t('fund_name_loading') : code)}
                        </strong>
                        <span className="asset-code">{code}</span>
                    </div>
                    <div className="fund-card-pills">
                        {hasFee && <span className="ledger-pill">{t('goal_fund_fee_pill')}</span>}
                        {hasLimit && <span className="ledger-pill ledger-pill-warning">{t('goal_fund_limit_pill')}</span>}
                        {subTarget && (
                            <span className="ledger-pill ledger-pill-accent">
                                {t('goal_fund_sub_pill').replace('{primary}', fundNames[subTarget] || subTarget)}
                            </span>
                        )}
                        {historyProxy && (
                            <span className="history-badge">
                                {t('history_proxy')} · {historyProxy.proxy_code}
                                <button type="button" className="icon-btn" aria-label={`${t('history_remove')} · ${code}`} onClick={() => onRemoveHistoryProxy(code)}>
                                    <X size={13} />
                                </button>
                            </span>
                        )}
                    </div>
                </div>

                <div className="fund-card-controls">
                    <select
                        className="form-input fund-category-select"
                        aria-label={`${t('header_asset_category')} ${fundName || code}`}
                        value={category}
                        onChange={e => handleAssetCategoryChange(code, e.target.value)}
                    >
                        {ASSET_CATEGORY_OPTIONS.map(option => <option key={option} value={option}>{t(`asset_category_${option}`)}</option>)}
                    </select>
                    <button type="button" className="text-link-btn fund-settings-btn" aria-expanded={expanded} onClick={() => setExpanded(prev => !prev)}>
                        <SlidersHorizontal size={14} aria-hidden="true" />
                        <span>{t(expanded ? 'goal_fund_settings_close' : 'goal_fund_settings_toggle')}</span>
                    </button>
                    <button type="button" className="icon-btn" onClick={() => handleRemoveAsset(code)} aria-label={t('workbench_remove_fund').replace('{fund}', fundName || code)}>
                        <X size={16} />
                    </button>
                </div>
            </div>

            {expanded && (
                <div className="fund-card-drawer">
                    <div className="fund-drawer-grid">
                        <label className="form-group">
                            <span className="form-label">{t('header_substitute_for')}</span>
                            <select
                                className="form-input"
                                value={substitutes[code] || ''}
                                onChange={e => handleSubstituteForChange(code, e.target.value)}
                                disabled={primaryLocked}
                                title={t(primaryLocked ? 'substitute_primary_locked' : 'substitute_for_help')}
                            >
                                <option value="">{t('substitute_none')}</option>
                                {fundCodes.filter(p => p !== code && !substitutes[p]).map(p => <option key={p} value={p}>{fundNames[p] || p}</option>)}
                            </select>
                        </label>
                        {FEE_FIELDS.map(([label, placeholder], idx) => (
                            <label className="form-group" key={label}>
                                <span className="form-label">{t(label)}</span>
                                <input type="number" step="0.01" className="form-input" value={fees[idx] ?? ''} onChange={e => feeHandlers[idx](code, e.target.value)} placeholder={placeholder} />
                            </label>
                        ))}
                        {LIMIT_FIELDS.map(([label, field]) => (
                            <label className="form-group" key={field}>
                                <span className="form-label">{t(label)}</span>
                                <input type="number" step="1" min="0" className="form-input" value={limits?.[field] ?? ''} onChange={e => handleInvestmentLimitChange(code, field, e.target.value)} placeholder={t('limit_unlimited')} />
                            </label>
                        ))}
                    </div>
                    <p className="field-help">{t('manage_fee_note')}</p>
                </div>
            )}
        </article>
    );
}

export default function AssetSetupSection({ canOpenStep2 }) {
    const { t } = useLanguage();
    const wb = useWorkbench();
    const {
        fundCodes, fundNames, fundSubstituteFor, startDate, endDate, updateBacktestDate,
        handleAddFundCode, handleAnalysisSubmit, setGoalStep, pendingHistoryCheck,
        onApplyHistoryProxiesBatch, onSkipHistoryProxyPrecheck, loading
    } = wb;
    const [currentInput, setCurrentInput] = useState('');
    const [searchingCheck, setSearchingCheck] = useState(null);
    const addFund = () => { if (handleAddFundCode(currentInput.trim())) setCurrentInput(''); };

    return (
        <section id="step-assets" className="workspace-section" aria-labelledby="assets-heading" tabIndex={-1}>
            <form onSubmit={handleAnalysisSubmit} className="main-form">
                <fieldset disabled={loading.analysis} className="asset-config-fields">
                    <div className="dashboard-card wizard-card">
                        <div className="card-header">
                            <div>
                                <h3 id="assets-heading" className="card-title">{t('goal_fund_count').replace('{count}', fundCodes.length)}</h3>
                                <p className="panel-copy">{t('goal_step1_intro')}</p>
                            </div>
                        </div>

                        <div className="form-group fund-add-field">
                            <label className="form-label" htmlFor="fundCodeInput">{t('add_fund_label')}</label>
                            <div className="inline-actions">
                                <input
                                    type="text"
                                    id="fundCodeInput"
                                    className="form-input"
                                    value={currentInput}
                                    onChange={e => setCurrentInput(e.target.value)}
                                    onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); addFund(); } }}
                                    placeholder={t('input_placeholder')}
                                />
                                <button type="button" className="btn btn-secondary" onClick={addFund}>
                                    <Plus size={16} aria-hidden="true" />
                                    {t('add_btn')}
                                </button>
                            </div>
                        </div>

                        {fundCodes.length ? (
                            <div className="fund-card-list">
                                {fundCodes.map(code => <FundCard key={code} code={code} wb={wb} t={t} />)}
                            </div>
                        ) : (
                            <div className="asset-empty-state">
                                <span className="empty-state-icon"><FolderPlus aria-hidden="true" size={22} /></span>
                                <div>
                                    <h4>{t('workbench_empty_assets')}</h4>
                                    <p>{t('workbench_empty_assets_help')}</p>
                                </div>
                            </div>
                        )}

                        <details className="workbench-drawer date-range-drawer">
                            <summary>
                                <span className="drawer-summary-inline">
                                    <Calendar size={15} aria-hidden="true" />
                                    {t('goal_date_range_toggle')}
                                    <small>{startDate} – {endDate}</small>
                                </span>
                                <ChevronDown size={15} aria-hidden="true" />
                            </summary>
                            <div className="drawer-content">
                                <p className="field-help">{t('goal_date_range_note')}</p>
                                <div className="date-fields">
                                    <label className="form-label">
                                        {t('start_date')}
                                        <input type="date" className="form-input" value={startDate} onChange={e => updateBacktestDate('startDate', e.target.value)} />
                                    </label>
                                    <label className="form-label">
                                        {t('end_date')}
                                        <input type="date" className="form-input" value={endDate} onChange={e => updateBacktestDate('endDate', e.target.value)} />
                                    </label>
                                </div>
                                <div className="inline-actions date-presets">
                                    {PRESETS.map(([years, label]) => {
                                        const [start, end] = dateRange(years);
                                        return (
                                            <button
                                                key={years}
                                                type="button"
                                                className="btn btn-secondary"
                                                aria-pressed={startDate === start && endDate === end}
                                                onClick={() => { updateBacktestDate('startDate', start); updateBacktestDate('endDate', end); }}
                                            >
                                                {t(label)}
                                            </button>
                                        );
                                    })}
                                </div>
                            </div>
                        </details>

                        {pendingHistoryCheck && (
                            <HistoryReview
                                check={pendingHistoryCheck}
                                startDate={startDate}
                                endDate={endDate}
                                fundNames={fundNames}
                                substitutes={fundSubstituteFor}
                                onApply={entries => onApplyHistoryProxiesBatch(entries, true)}
                                onSearchChange={setSearchingCheck}
                                onContinue={searchingCheck === pendingHistoryCheck ? null : onSkipHistoryProxyPrecheck}
                            />
                        )}
                        {pendingHistoryCheck?.funds?.length > 0 && searchingCheck !== pendingHistoryCheck && (
                            <HistoryProxyBatchCard
                                funds={pendingHistoryCheck.funds}
                                fundNames={fundNames}
                                mode="precheck"
                                busy={loading.analysis}
                                onApplyBatch={onApplyHistoryProxiesBatch}
                                onSkip={onSkipHistoryProxyPrecheck}
                            />
                        )}

                        <div className="wizard-footer-nav">
                            {canOpenStep2 ? (
                                <button type="button" className="text-link-btn" onClick={() => setGoalStep(2)}>
                                    {t('goal_next_existing_cta')}
                                </button>
                            ) : <span />}
                            <button
                                type="submit"
                                className={pendingHistoryCheck ? 'text-link-btn' : 'btn btn-primary btn-lg analyze-button'}
                                aria-busy={loading.analysis}
                                disabled={loading.analysis || fundCodes.length === 0}
                            >
                                {t(loading.analysis ? 'review_checking' : pendingHistoryCheck ? 'review_retry' : 'goal_next_analyze_cta')}
                                <ArrowRight size={17} aria-hidden="true" />
                            </button>
                        </div>
                    </div>
                </fieldset>
            </form>
        </section>
    );
}
