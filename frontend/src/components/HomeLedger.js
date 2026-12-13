import React from 'react';
import { ArrowRight, CalendarCheck2, CheckCircle2, Compass, SlidersHorizontal } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { groupWeightsByCategory } from '../hooks/workbenchHelpers';
import { formatPercentValue } from '../portfolioViewUtils';
import { chartPalette } from './workbenchChartTheme';
import AgentRadarBar from './agent/AgentRadarBar';

const formatLedgerAmount = value => Number.isFinite(value)
    ? value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '0.00';

function sumRecordedHoldings(initialHoldings) {
    return Object.values(initialHoldings || {}).reduce((sum, raw) => {
        const value = parseFloat(raw);
        return Number.isFinite(value) && value > 0 ? sum + value : sum;
    }, 0);
}

export default function HomeLedger({
    fundCodes,
    fundAssetCategories,
    confirmedPoint,
    selectedPoint,
    hasConfirmedTarget,
    hasTarget,
    incompatibility,
    initialHoldings,
    currentCash,
    hasRecommendation,
    workbench,
    onAskAgent,
    onOpenMonthly,
    onOpenGoal
}) {
    const { t } = useLanguage();
    const holdingsTotal = sumRecordedHoldings(initialHoldings);
    const parsedCash = parseFloat(currentCash);
    const cashTotal = Number.isFinite(parsedCash) && parsedCash > 0 ? parsedCash : 0;
    const recordedTotal = holdingsTotal + cashTotal;
    const activeTarget = hasConfirmedTarget ? confirmedPoint : (hasTarget ? selectedPoint : null);
    const categorySlices = activeTarget ? groupWeightsByCategory(activeTarget.weights, fundAssetCategories, t) : [];

    if (!activeTarget) {
        return (
            <section className="ledger-home" aria-labelledby="home-welcome-heading">
                <div className="ledger-hero-card ledger-onboarding">
                    <span className="ledger-kicker">{t('home_kicker')}</span>
                    <h2 id="home-welcome-heading" className="ledger-hero-title">{t('home_welcome_title')}</h2>
                    <p className="ledger-hero-copy">{t('home_welcome_subtitle')}</p>

                    {confirmedPoint && incompatibility && (
                        <div role="alert" className="inline-alert inline-alert-warning">
                            <strong>{t('home_target_incompatible_notice')}</strong>
                            <span>{incompatibility}</span>
                        </div>
                    )}

                    <ol className="onboarding-steps">
                        <li>
                            <strong>{t('home_step1_title')}</strong>
                            <p>{t('home_step1_desc')}</p>
                        </li>
                        <li>
                            <strong>{t('home_step2_title')}</strong>
                            <p>{t('home_step2_desc')}</p>
                        </li>
                        <li>
                            <strong>{t('home_step3_title')}</strong>
                            <p>{t('home_step3_desc')}</p>
                        </li>
                    </ol>

                    <div className="ledger-hero-actions">
                        <button type="button" className="btn btn-primary btn-lg" onClick={() => onOpenGoal(1)}>
                            {t('home_start_setup_cta')}
                            <ArrowRight size={17} aria-hidden="true" />
                        </button>
                    </div>
                </div>
            </section>
        );
    }

    return (
        <section className="ledger-home" aria-labelledby="home-overview-heading">
            <div className="ledger-home-intro">
                <span className="ledger-kicker">{t('home_kicker')}</span>
                <h2 id="home-overview-heading" className="ledger-hero-title">{t('home_title')}</h2>
                <p className="ledger-hero-copy">{t('home_subtitle')}</p>
            </div>

            <div className="ledger-summary-card">
                <div className="ledger-snapshot-row">
                    <div>
                        <span className="ledger-meta-label">{t('home_total_assets_label')}</span>
                        <div className="ledger-total-figure">¥{formatLedgerAmount(recordedTotal)}</div>
                        <p className="ledger-meta-note">{t('home_total_assets_note')}</p>
                    </div>
                    <div className="ledger-bucket-split">
                        <div>
                            <span>{t('home_holdings_part')}</span>
                            <strong>¥{formatLedgerAmount(holdingsTotal)}</strong>
                        </div>
                        <div>
                            <span>{t('home_cash_part')}</span>
                            <strong>¥{formatLedgerAmount(cashTotal)}</strong>
                        </div>
                    </div>
                </div>

                <div className="ledger-target-preview">
                    <div className="ledger-target-head">
                        <span className="ledger-meta-label">
                            <Compass size={14} aria-hidden="true" />
                            {t('home_target_title')}
                        </span>
                        <span className="ledger-pill">
                            {t('home_target_funds_count').replace('{count}', fundCodes.length)}
                        </span>
                    </div>
                    <div className="category-bar-track" aria-hidden="true">
                        {categorySlices.map((slice, index) => (
                            <span
                                key={slice.key}
                                style={{
                                    width: formatPercentValue(slice.weight, 4),
                                    backgroundColor: chartPalette[index % chartPalette.length]
                                }}
                            />
                        ))}
                    </div>
                    <ul className="category-bar-legend">
                        {categorySlices.map((slice, index) => (
                            <li key={slice.key}>
                                <span
                                    className="legend-swatch"
                                    style={{ backgroundColor: chartPalette[index % chartPalette.length] }}
                                />
                                <span>{slice.label}</span>
                                <strong>{formatPercentValue(slice.weight, 1)}</strong>
                            </li>
                        ))}
                    </ul>
                </div>
            </div>

            <AgentRadarBar variant="home" workbench={workbench} onAskAgent={onAskAgent} />

            <div className="ledger-entry-grid">
                <article className="ledger-entry-card ledger-entry-primary">
                    <div className="entry-card-top">
                        <span className="entry-icon entry-icon-primary"><CalendarCheck2 size={20} aria-hidden="true" /></span>
                        {hasRecommendation && (
                            <span className="ledger-pill ledger-pill-success">
                                <CheckCircle2 size={13} aria-hidden="true" />
                                {t('home_last_plan_badge')}
                            </span>
                        )}
                    </div>
                    <h3>{t('home_action_monthly_title')}</h3>
                    <p>{t('home_action_monthly_desc')}</p>
                    <div className="entry-card-actions">
                        <button type="button" className="btn btn-primary" onClick={() => onOpenMonthly(1)}>
                            {t('home_action_monthly_cta')}
                            <ArrowRight size={16} aria-hidden="true" />
                        </button>
                        {hasRecommendation && (
                            <button type="button" className="text-link-btn" onClick={() => onOpenMonthly(3)}>
                                {t('home_view_last_plan')}
                            </button>
                        )}
                    </div>
                </article>

                <article className="ledger-entry-card">
                    <div className="entry-card-top">
                        <span className="entry-icon"><SlidersHorizontal size={20} aria-hidden="true" /></span>
                    </div>
                    <h3>{t('home_action_goal_title')}</h3>
                    <p>{t('home_action_goal_desc')}</p>
                    <div className="entry-card-actions">
                        <button type="button" className="btn btn-secondary" onClick={() => onOpenGoal(1)}>
                            {t('home_action_goal_cta')}
                            <ArrowRight size={16} aria-hidden="true" />
                        </button>
                    </div>
                </article>
            </div>
        </section>
    );
}
