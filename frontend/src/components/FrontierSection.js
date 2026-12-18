import React, { useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { ArrowRight, BarChart3, ChevronDown, Info, LockKeyhole, RotateCcw } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { formatPercentValue, formatRatio, getRecommendedFrontierPoint, getRecommendationEvidence } from '../portfolioViewUtils';
import TargetChangePreview, { isPathTarget, sameTargetWeights } from '../TargetChangePreview';
import TargetAuditCard from './TargetAuditCard';
import HistoryWindowBanner from './HistoryWindowBanner';
import ManualTargetEditor from './ManualTargetEditor';
import PlainGoalCards, { formatOptionalPercent } from './PlainGoalCards';
import AllocationPathSlider from './AllocationPathSlider';
import HistoryProxyBatchCard, { getActionableProxyFunds } from './HistoryProxyBatchCard';
import { chartPalette, chartText, chartTooltip } from './workbenchChartTheme';

const getPointCoordinates = point => (
    Number.isFinite(point?.risk) && Number.isFinite(point?.return) ? [[point.risk, point.return]] : []
);

function getFrontierOptions(analysisResult, selectedPoint, targetPreview, t) {
    const frontierData = analysisResult.efficient_frontier.map(p => [p.risk, p.return, p.weights]);
    return {
        animation: false,
        backgroundColor: 'transparent',
        textStyle: chartText,
        title: {
            text: `${t('efficient_frontier')} ${t('title_suffix_theory')}`,
            left: 'center',
            top: 8,
            textStyle: { fontSize: 14, fontWeight: 600, color: '#1C1E1B' }
        },
        tooltip: {
            ...chartTooltip,
            formatter: p => {
                const risk = (p.data[0] * 100).toFixed(2);
                const ret = (p.data[1] * 100).toFixed(2);
                return `<b>${t('frontier_fixed_statistics')}</b><br/>${t('tooltip_expected_return')}: ${ret}%<br/>${t('tooltip_expected_risk')}: ${risk}%<br/>${t('frontier_not_oos')}`;
            }
        },
        xAxis: {
            type: 'value',
            name: t('theoretical_vol'),
            nameLocation: 'middle',
            nameGap: 31,
            axisLabel: { formatter: v => `${(v * 100).toFixed(2)}%`, color: '#5F635B', hideOverlap: true },
            axisLine: { lineStyle: { color: '#D8D5CC' } },
            splitLine: { lineStyle: { color: 'rgba(28,30,27,0.07)' } },
            min: 'dataMin'
        },
        yAxis: {
            type: 'value',
            name: t('expected_return'),
            nameLocation: 'middle',
            nameGap: 47,
            axisLabel: { formatter: v => `${(v * 100).toFixed(1)}%`, color: '#5F635B' },
            axisLine: { lineStyle: { color: '#D8D5CC' } },
            splitLine: { lineStyle: { color: 'rgba(28,30,27,0.07)' } },
            min: 'dataMin'
        },
        grid: { top: 64, right: '9%', bottom: 52, left: '10%', containLabel: true },
        series: [
            {
                type: 'scatter',
                data: frontierData,
                symbolSize: 10,
                itemStyle: { color: '#5E8A78', opacity: 0.85 }
            },
            {
                name: t('selected_point'),
                type: 'scatter',
                silent: true,
                data: getPointCoordinates(
                    analysisResult.efficient_frontier.find(point => sameTargetWeights(point, selectedPoint)) || selectedPoint
                ),
                symbolSize: 18,
                itemStyle: { color: '#1F2420', borderColor: '#FFFFFF', borderWidth: 2 },
                z: 10
            },
            {
                name: t('target_candidate'),
                type: 'scatter',
                silent: true,
                symbol: 'diamond',
                data: getPointCoordinates(targetPreview?.point),
                symbolSize: 22,
                itemStyle: { color: '#B57D2C', borderColor: '#FFFFFF', borderWidth: 2 },
                z: 11
            }
        ]
    };
}

function QuickProxyBanner({ historyWindow, fundNames, historyActions, loading, t }) {
    if (!historyWindow) return null;
    const actionableFunds = getActionableProxyFunds(historyWindow);
    const rejectedSplices = (historyWindow.proxy_splices || []).filter(
        row => row.status === 'rejected_quality' || row.status === 'unavailable'
    );
    if (!actionableFunds.length && !rejectedSplices.length) return null;

    const rejectedSummary = rejectedSplices
        .map(row => `${fundNames[row.fund_code] || row.fund_code} ← ${row.proxy_name || row.proxy_code}`)
        .join('、');

    return (
        <>
            {actionableFunds.length > 0 && (
                <HistoryProxyBatchCard
                    funds={actionableFunds}
                    fundNames={fundNames}
                    mode="rerun"
                    busy={Boolean(loading?.analysis)}
                    onApplyBatch={entries => {
                        if (historyActions?.onBindHistoryProxiesBatch) {
                            historyActions.onBindHistoryProxiesBatch(entries);
                        } else if (entries[0] && historyActions?.onBindHistoryProxy) {
                            const { fundCode, proxyCode, source } = entries[0];
                            historyActions.onBindHistoryProxy(fundCode, proxyCode, source);
                        }
                    }}
                />
            )}
            {rejectedSplices.length > 0 && (
                <div className="state-notice state-warning" role="status">
                    {t('goal_proxy_rejected_notice').replace('{items}', rejectedSummary)}
                </div>
            )}
        </>
    );
}

export default function FrontierSection({
    analysisResult, selectedPoint, fundNames, fundAssetCategories = {}, loading, previousTarget,
    targetPreview, targetNotice, previewTarget, confirmTargetChange, cancelPreview, canUndoTarget,
    hasConfirmedTarget, fundCodes, incompatible, onReview, onSubstituteChange, substitutes,
    historyActions, onOpenMonthly, onOpenResearch
}) {
    const { t } = useLanguage();
    const recommendedPoint = getRecommendedFrontierPoint(analysisResult);
    const recommendationEvidence = getRecommendationEvidence(analysisResult);
    const candidates = analysisResult?.target_candidates;
    const allAuditCandidates = candidates
        ? { ...(candidates.candidates || {}), ...(candidates.legacy_candidates || {}) }
        : null;
    const legacyEntries = Object.entries(candidates?.legacy_candidates || {});
    const defaultAuditCandidate = candidates?.candidates?.[candidates.default_candidate_id]
        ?? candidates?.candidates?.[candidates?.primary_candidate_ids?.[0]]
        ?? Object.values(candidates?.candidates || {})[0]
        ?? null;
    const [inspection, setInspection] = useState(null);
    const auditPoint = targetPreview?.point ?? (inspection?.analysis === analysisResult ? inspection.point : null)
        ?? defaultAuditCandidate ?? recommendedPoint;

    const inspect = point => {
        setInspection({ analysis: analysisResult, point });
        if (Object.keys(point?.weights || {}).length) previewTarget(point);
        else cancelPreview();
    };

    const onChartClick = ({ seriesIndex, dataIndex }) => {
        if (seriesIndex === undefined || seriesIndex === 0) {
            inspect(analysisResult.efficient_frontier[dataIndex]);
        }
    };

    return (
        <section id="step-frontier" className="workspace-section" aria-labelledby="frontier-heading" tabIndex={-1}>
            <div className="dashboard-card wizard-card">
                <div className="card-header justify-between">
                    <div>
                        <h3 id="frontier-heading" className="card-title">{t('goal_step2_label')}</h3>
                        <p className="panel-copy">{t('goal_step2_intro')}</p>
                    </div>
                </div>

                <QuickProxyBanner
                    historyWindow={analysisResult?.history_window}
                    fundNames={fundNames}
                    historyActions={historyActions}
                    loading={loading}
                    t={t}
                />

                {incompatible && (
                    <div role="alert" className="recommendation-diagnostic diagnostic-warning">
                        <strong>{t('incompatible_saved_target')}</strong>
                        <p>{t('incompatible_target_help')}</p>
                        <p>{incompatible}</p>
                    </div>
                )}

                {hasConfirmedTarget && (
                    <div className="confirmed-target">
                        <div className="confirmed-target-head">
                            <h4><LockKeyhole size={15} aria-hidden="true" />{t('goal_current_locked_title')}</h4>
                            <span className="ledger-pill ledger-pill-success">{t('goal_current_locked_badge')}</span>
                        </div>
                        <div className="target-weight-track" aria-hidden="true">
                            {Object.entries(selectedPoint.weights).map(([code, weight], index) => (
                                <span key={code} style={{ width: formatPercentValue(weight, 6), backgroundColor: chartPalette[index % chartPalette.length] }} />
                            ))}
                        </div>
                        <ul className="target-weight-legend">
                            {Object.entries(selectedPoint.weights).map(([code, weight], index) => (
                                <li key={code}>
                                    <span className="legend-swatch" style={{ backgroundColor: chartPalette[index % chartPalette.length] }} />
                                    {code === 'RiskFree' ? t('risk_free_asset') : (fundNames[code] || code)}{' '}
                                    <strong>{formatPercentValue(weight)}</strong>
                                </li>
                            ))}
                        </ul>
                        <p className="panel-copy">{t('target_memory_hint')}</p>
                        <div className="inline-actions target-actions">
                            {canUndoTarget && (
                                <button
                                    type="button"
                                    className="text-link-btn"
                                    onClick={() => previewTarget(isPathTarget(previousTarget)
                                        ? previousTarget
                                        : { ...previousTarget, risk: null, return: null, risk_audit: null }, true)}
                                >
                                    <RotateCcw size={14} aria-hidden="true" />
                                    {t('target_undo')}
                                </button>
                            )}
                            {onOpenMonthly && (
                                <button type="button" className="btn btn-primary" onClick={() => onOpenMonthly(1)}>
                                    {t('goal_confirmed_next_monthly_cta')}
                                    <ArrowRight size={15} aria-hidden="true" />
                                </button>
                            )}
                        </div>
                    </div>
                )}

                {targetNotice && <p role="status" className="state-notice state-success">{t(targetNotice)}</p>}

                {!analysisResult && fundCodes.length > 0 && (
                    <div className="goal-reanalyze-box">
                        <p className="panel-copy">{t('goal_no_analysis_prompt')}</p>
                        <button type="button" className="btn btn-secondary" disabled={loading.analysis} aria-busy={loading.analysis} onClick={onReview}>
                            {loading.analysis ? t('analyzing') : t('review_candidates')}
                        </button>
                    </div>
                )}

                {analysisResult?.analysis_status === 'target_only_fallback' && (
                    <div role="status" className="recommendation-diagnostic diagnostic-warning">
                        {(incompatible || hasConfirmedTarget) && analysisResult.fallback_target?.target_source === 'equal_weight_fallback'
                            ? <>{t(incompatible ? 'review_fallback_incompatible' : 'review_fallback_saved')}{' '}{analysisResult.blocked_fund_codes?.join(', ')}</>
                            : analysisResult.fallback_message}
                    </div>
                )}

                {candidates?.candidates && (
                    <PlainGoalCards
                        targetCandidates={candidates}
                        selectedPoint={selectedPoint}
                        hasConfirmedTarget={hasConfirmedTarget}
                        fundNames={fundNames}
                        fundAssetCategories={fundAssetCategories}
                        onSelectCandidate={inspect}
                    />
                )}

                {candidates?.allocation_path?.points?.length > 1 && (
                    <AllocationPathSlider
                        allocationPath={candidates.allocation_path}
                        selectedPoint={selectedPoint}
                        hasConfirmedTarget={hasConfirmedTarget}
                        fundNames={fundNames}
                        fundAssetCategories={fundAssetCategories}
                        onSelectPoint={inspect}
                    />
                )}

                {targetPreview && (
                    <TargetChangePreview
                        current={(hasConfirmedTarget || incompatible) ? selectedPoint : null}
                        candidate={targetPreview.point}
                        fundNames={fundNames}
                        busy={loading.analysis || loading.strategy || loading.recommendation}
                        onConfirm={confirmTargetChange}
                        onCancel={cancelPreview}
                    />
                )}

                <div className="ledger-drawers">
                    {fundCodes.length > 0 && (
                        <details className="workbench-drawer">
                            <summary>{t('goal_manual_toggle')}</summary>
                            <div className="drawer-content">
                                <ManualTargetEditor
                                    key={JSON.stringify([fundCodes, substitutes, selectedPoint?.weights, inspection?.point?.weights])}
                                    fundCodes={fundCodes}
                                    fundNames={fundNames}
                                    substitutes={substitutes}
                                    base={targetPreview?.point ?? selectedPoint ?? auditPoint}
                                    onPreview={previewTarget}
                                    onStartEdit={cancelPreview}
                                />
                            </div>
                        </details>
                    )}

                    {analysisResult && (
                        <details className="workbench-drawer pro-view-drawer" data-testid="goal-pro-view">
                            <summary>{t('goal_pro_view_toggle')}</summary>
                            <div className="drawer-content pro-view-stack">
                                <p className="panel-copy">{t('goal_pro_view_subtitle')}</p>

                                <HistoryWindowBanner historyWindow={analysisResult.history_window} {...historyActions} />

                                {analysisResult.analysis_status !== 'target_only_fallback' && analysisResult.efficient_frontier?.length > 0 && (
                                    <>
                                        {recommendedPoint && (
                                            <div className="inline-actions target-actions">
                                                <button
                                                    type="button"
                                                    className="text-link-btn"
                                                    onClick={() => inspect(recommendedPoint)}
                                                    disabled={hasConfirmedTarget && sameTargetWeights(recommendedPoint, selectedPoint)}
                                                >
                                                    <RotateCcw size={15} aria-hidden="true" />
                                                    {t('reset_to_recommended_point')}
                                                </button>
                                            </div>
                                        )}
                                        <ReactECharts
                                            className="frontier-chart"
                                            option={getFrontierOptions(analysisResult, selectedPoint, targetPreview, t)}
                                            style={{ height: 'var(--frontier-height)' }}
                                            onEvents={{ click: onChartClick }}
                                        />
                                        <div className="frontier-caption">
                                            <p>{t('chart_hint')}</p>
                                            <span><i className="frontier-marker confirmed-marker" />{t('workbench_confirmed_target')}</span>
                                            <span><i className="frontier-marker candidate-marker" />{t('target_candidate')}</span>
                                        </div>
                                    </>
                                )}

                                {legacyEntries.length > 0 && (
                                    <section className="legacy-candidates-section" data-testid="legacy-research-candidates" aria-labelledby="legacy-candidates-heading">
                                        <h4 id="legacy-candidates-heading">{t('goal_legacy_section_title')}</h4>
                                        <p className="panel-copy">{t('goal_legacy_section_subtitle')}</p>
                                        <ul className="legacy-candidates-list">
                                            {legacyEntries.map(([id, cand]) => {
                                                const hasWeights = Object.keys(cand?.weights || {}).length > 0;
                                                const limitKey = cand?.legacy_limitation_code ? `legacy_limit_${cand.legacy_limitation_code}` : null;
                                                return (
                                                    <li key={id} className="legacy-candidate-item">
                                                        <div className="legacy-candidate-copy">
                                                            <strong>{t(`candidate_${id}`)}</strong>
                                                            {limitKey && <p>{t(limitKey)}</p>}
                                                            <span className="legacy-candidate-meta">
                                                                {hasWeights
                                                                    ? `${t('goal_metric_cagr')} ${formatOptionalPercent(cand.cagr, 2)} · ${t('goal_metric_mdd')} ${formatOptionalPercent(cand.max_drawdown, 2)} · ${t('goal_metric_volatility')} ${formatOptionalPercent(cand.volatility ?? cand.risk, 2)}`
                                                                    : t('candidate_unavailable')}
                                                            </span>
                                                        </div>
                                                        <button
                                                            type="button"
                                                            className="btn btn-secondary"
                                                            onClick={() => inspect(cand)}
                                                        >
                                                            {t('goal_legacy_inspect_cta')}
                                                        </button>
                                                    </li>
                                                );
                                            })}
                                        </ul>
                                    </section>
                                )}

                                <TargetAuditCard
                                    candidates={allAuditCandidates}
                                    point={auditPoint}
                                    duplicateWarnings={analysisResult.duplicate_exposure_warnings}
                                    substitutes={substitutes}
                                    onInspect={inspect}
                                    onSubstituteChange={onSubstituteChange}
                                />

                                {analysisResult.warnings?.length > 0 && (
                                    <details className="methodology-notes">
                                        <summary>
                                            <span className="methodology-summary-icon"><Info size={15} /></span>
                                            <span className="methodology-summary-copy">
                                                <strong>{t('methodology_notes_title')}</strong>
                                                <small>{t('methodology_notes_summary').replace('{count}', analysisResult.warnings.length)}</small>
                                            </span>
                                            <ChevronDown className="methodology-chevron" size={17} aria-hidden="true" />
                                        </summary>
                                        <div className="methodology-list">
                                            {analysisResult.warnings.map((warning, index) => (
                                                <div className="methodology-item" key={index}>
                                                    <span>{String(index + 1).padStart(2, '0')}</span>
                                                    <p>{warning}</p>
                                                </div>
                                            ))}
                                        </div>
                                    </details>
                                )}

                                {recommendationEvidence && (
                                    <div data-testid="recommendation-evidence" className="evidence-card">
                                        <div className="evidence-card-header">
                                            <h4>{t('recommendation_basis_title')}</h4>
                                            <span>
                                                {t('recommendation_candidates')
                                                    .replace('{eligible}', recommendationEvidence.eligibleCount)
                                                    .replace('{total}', recommendationEvidence.totalCount)}
                                            </span>
                                        </div>
                                        <p className="evidence-copy">{t('recommendation_basis_explanation')}</p>
                                        <details data-testid="dynamic-frontier-diagnostic">
                                            <summary>{t('dynamic_frontier_title')}</summary>
                                            <p className="evidence-copy">{t('dynamic_frontier_explanation')}</p>
                                            <p className="evidence-copy">
                                                {t('dynamic_frontier_period')
                                                    .replace('{start}', recommendationEvidence.point.frontier_walk_forward_start_date || '—')
                                                    .replace('{end}', recommendationEvidence.point.frontier_walk_forward_end_date || '—')
                                                    .replace('{months}', recommendationEvidence.point.frontier_walk_forward_observations ?? '—')}
                                            </p>
                                            <div className="evidence-metrics">
                                                <div>
                                                    <div className="metric-label">{t('oos_excess_sharpe')}</div>
                                                    <div className="metric-value metric-neutral">{formatRatio(recommendationEvidence.point.frontier_walk_forward_sharpe)}</div>
                                                </div>
                                                <div>
                                                    <div className="metric-label">{t('walk_forward_return')}</div>
                                                    <div className="metric-value metric-success">{formatPercentValue(recommendationEvidence.point.frontier_walk_forward_annualized_return)}</div>
                                                </div>
                                                <div>
                                                    <div className="metric-label">{t('walk_forward_max_dd')}</div>
                                                    <div className="metric-value metric-warning">{formatPercentValue(recommendationEvidence.point.frontier_walk_forward_max_drawdown)}</div>
                                                </div>
                                                <div>
                                                    <div className="metric-label">{t('walk_forward_stability')}</div>
                                                    <div className="metric-value metric-violet">{formatPercentValue(recommendationEvidence.point.frontier_walk_forward_weight_stability, 1)}</div>
                                                </div>
                                            </div>
                                        </details>
                                        {recommendationEvidence.confidence === 'limited' && (
                                            <p className="evidence-caveat">{t('recommendation_limited_confidence')}</p>
                                        )}
                                    </div>
                                )}

                                {onOpenResearch && (
                                    <div className="inline-actions">
                                        <button type="button" className="btn btn-secondary" onClick={onOpenResearch}>
                                            <BarChart3 size={15} aria-hidden="true" />
                                            {t('nav_research_hub')}
                                        </button>
                                    </div>
                                )}
                            </div>
                        </details>
                    )}
                </div>
            </div>
        </section>
    );
}
