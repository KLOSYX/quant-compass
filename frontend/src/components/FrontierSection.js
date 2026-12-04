import React, { useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { ChevronDown, Info, LockKeyhole, RotateCcw, TrendingUp } from 'lucide-react';
import AssetDiagnosticsPanel from '../AssetDiagnosticsPanel';
import { useLanguage } from '../LanguageContext';
import { formatPercentValue, formatRatio, getRecommendedFrontierPoint, getRecommendationEvidence } from '../portfolioViewUtils';
import TargetChangePreview, { sameTargetWeights } from '../TargetChangePreview';
import TargetAuditCard from './TargetAuditCard';
import HistoryWindowBanner from './HistoryWindowBanner';
import ManualTargetEditor from './ManualTargetEditor';
import { chartPalette, chartText, chartTooltip } from './workbenchChartTheme';

const getPointCoordinates = point => (
    Number.isFinite(point?.risk) && Number.isFinite(point?.return) ? [[point.risk, point.return]] : []
);

function getFrontierOptions(analysisResult, selectedPoint, targetPreview, t) {
    const frontierData = analysisResult.efficient_frontier.map(p => [
        p.risk, p.return, p.weights
    ]);
    const xName = t('theoretical_vol');
    const yName = t('expected_return');
    const titleSuffix = t('title_suffix_theory');

    return {
        animation: false,
        backgroundColor: 'transparent',
        textStyle: chartText,
        title: {
            text: `${t('efficient_frontier')} ${titleSuffix}`,
            left: 'center',
            top: 8,
            textStyle: { fontSize: 15, fontWeight: 600, color: '#f3f0e8' }
        },
        tooltip: {
            ...chartTooltip,
            formatter: (p) => {
                const risk = (p.data[0] * 100).toFixed(2);
                const ret = (p.data[1] * 100).toFixed(2);
                return `<b>${t('frontier_fixed_statistics')}</b><br/>${t('tooltip_expected_return')}: ${ret}%<br/>${t('tooltip_expected_risk')}: ${risk}%<br/>${t('frontier_not_oos')}`;
            }
        },
        xAxis: {
            type: 'value',
            name: xName,
            nameLocation: 'middle',
            nameGap: 31,
            axisLabel: { formatter: (v) => `${(v * 100).toFixed(2)}%`, color: '#a2a79a', hideOverlap: true },
            axisLine: { lineStyle: { color: 'rgba(218,224,210,0.22)' } },
            splitLine: { lineStyle: { color: 'rgba(218,224,210,0.07)' } },
            min: 'dataMin'
        },
        yAxis: {
            type: 'value',
            name: yName,
            nameLocation: 'middle',
            nameGap: 47,
            axisLabel: { formatter: (v) => `${(v * 100).toFixed(1)}%`, color: '#7d8478' },
            axisLine: { lineStyle: { color: 'rgba(218,224,210,0.22)' } },
            splitLine: { lineStyle: { color: 'rgba(218,224,210,0.07)' } },
            min: 'dataMin'
        },
        grid: { top: 64, right: '9%', bottom: 52, left: '10%', containLabel: true },
        series: [
            {
                type: 'scatter',
                data: frontierData,
                symbolSize: 10,
                itemStyle: { color: '#8da7a4', opacity: 0.88 }
            },
            {
                name: t('selected_point'),
                type: 'scatter',
                silent: true,
                data: getPointCoordinates(
                    analysisResult.efficient_frontier.find(point => sameTargetWeights(point, selectedPoint)) || selectedPoint
                ),
                symbolSize: 18,
                itemStyle: {
                    color: '#d9a441',
                    borderColor: '#f3f0e8',
                    borderWidth: 2
                },
                z: 10
            },
            {
                name: t('target_candidate'),
                type: 'scatter',
                silent: true,
                symbol: 'diamond',
                data: getPointCoordinates(targetPreview?.point),
                symbolSize: 22,
                itemStyle: { color: 'transparent', borderColor: '#f3f0e8', borderWidth: 2 },
                z: 11
            }
        ]
    };
}

export default function FrontierSection({
    analysisResult, selectedPoint, fundNames, loading, previousTarget, targetPreview, targetNotice,
    previewTarget, confirmTargetChange, cancelPreview, canUndoTarget, hasConfirmedTarget,
    fundCodes, incompatible, onReview, onSubstituteChange, substitutes, historyActions
}) {
    const { t } = useLanguage();
    const recommendedPoint = getRecommendedFrontierPoint(analysisResult);
    const recommendationEvidence = getRecommendationEvidence(analysisResult);
    const researchCount = (analysisResult?.asset_diagnostics?.length ?? 0)
        + Object.keys(analysisResult?.covariance_ablation?.segments || {}).length;
    const candidates = analysisResult?.target_candidates;
    const [inspection, setInspection] = useState(null);
    const auditPoint = targetPreview?.point ?? (inspection?.analysis === analysisResult ? inspection.point : null)
        ?? candidates?.candidates[candidates.default_candidate_id] ?? recommendedPoint;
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
            <div className="dashboard-card">
                <div className="card-header justify-between">
                    <h3 id="frontier-heading" className="card-title"><TrendingUp size={20} className="card-icon" /> {t('step_2_title')}</h3>
                </div>

                <HistoryWindowBanner historyWindow={analysisResult?.history_window} {...historyActions} />
                {incompatible && (
                    <div role="alert" className="recommendation-diagnostic diagnostic-warning">
                        <strong>{t('incompatible_saved_target')}</strong>
                        <p>{t('incompatible_target_help')}</p>
                        <p>{incompatible}</p>
                    </div>
                )}
                {!analysisResult && fundCodes.length > 0 && (
                    <button type="button" className="text-link-btn" disabled={loading.analysis} onClick={onReview}>{t('review_candidates')}</button>
                )}
                {analysisResult?.warnings?.length > 0 && (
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

                {hasConfirmedTarget && (
                    <div className="confirmed-target">
                        <h4><LockKeyhole size={15} />{t('workbench_confirmed_target')}</h4>
                        <div className="target-weight-track" aria-hidden="true">
                            {Object.entries(selectedPoint.weights).map(([code, weight], index) => (
                                <span key={code} style={{ width: formatPercentValue(weight, 6), backgroundColor: chartPalette[index % chartPalette.length] }} />
                            ))}
                        </div>
                        <ul className="target-weight-legend">
                            {Object.entries(selectedPoint.weights).map(([code, weight], index) => (
                                <li key={code}>
                                    <span className="legend-swatch" style={{ backgroundColor: chartPalette[index % chartPalette.length] }} />
                                    {fundNames[code] || code} <strong>{formatPercentValue(weight)}</strong>
                                </li>
                            ))}
                        </ul>
                        <p className="panel-copy">{t('target_memory_hint')}</p>
                    </div>
                )}
                {(recommendedPoint || canUndoTarget) && (
                    <div className="inline-actions target-actions">
                        {recommendedPoint && (
                            <button type="button" className="text-link-btn"
                                onClick={() => inspect(recommendedPoint)}
                                disabled={hasConfirmedTarget && sameTargetWeights(recommendedPoint, selectedPoint)}>
                                <RotateCcw size={15} />{t('reset_to_recommended_point')}
                            </button>
                        )}
                        {canUndoTarget && (
                            <button type="button" className="text-link-btn" onClick={() => previewTarget({ ...previousTarget, risk: null, return: null, risk_audit: null }, true)}>
                                {t('target_undo')}
                            </button>
                        )}
                    </div>
                )}
                {targetNotice && <p role="status" className="panel-copy">{t(targetNotice)}</p>}
                {analysisResult?.analysis_status === 'target_only_fallback' ? (
                    <div role="status" className="recommendation-diagnostic diagnostic-warning">
                        {(incompatible || hasConfirmedTarget) && analysisResult.fallback_target?.target_source === 'equal_weight_fallback'
                            ? <>{t(incompatible ? 'review_fallback_incompatible' : 'review_fallback_saved')}
                                {' '}{analysisResult.blocked_fund_codes?.join(', ')}</>
                            : analysisResult.fallback_message}
                    </div>
                ) : analysisResult && (
                    <>
                        <ReactECharts className="frontier-chart" option={getFrontierOptions(analysisResult, selectedPoint, targetPreview, t)} style={{ height: 'var(--frontier-height)' }} onEvents={{ 'click': onChartClick }} />
                        <div className="frontier-caption">
                            <p>{t('chart_hint')}</p>
                            <span><i className="frontier-marker confirmed-marker" />{t('workbench_confirmed_target')}</span>
                            <span><i className="frontier-marker candidate-marker" />{t('target_candidate')}</span>
                        </div>
                    </>
                )}
                {analysisResult && <TargetAuditCard candidates={candidates?.candidates} point={auditPoint}
                    duplicateWarnings={analysisResult.duplicate_exposure_warnings} substitutes={substitutes}
                    onInspect={inspect} onSubstituteChange={onSubstituteChange} />}
                {fundCodes.length > 0 && <ManualTargetEditor
                    key={JSON.stringify([fundCodes, substitutes, selectedPoint?.weights, inspection?.point?.weights])}
                    fundCodes={fundCodes} fundNames={fundNames} substitutes={substitutes}
                    base={targetPreview?.point ?? selectedPoint ?? auditPoint} onPreview={previewTarget} onStartEdit={cancelPreview} />}
                {targetPreview && <TargetChangePreview
                    current={(hasConfirmedTarget || incompatible) ? selectedPoint : null} candidate={targetPreview.point} fundNames={fundNames}
                    busy={loading.analysis || loading.strategy || loading.recommendation}
                    onConfirm={confirmTargetChange} onCancel={cancelPreview}
                />}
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
                            <p className="evidence-copy">{t('dynamic_frontier_period')
                                .replace('{start}', recommendationEvidence.point.frontier_walk_forward_start_date || '—')
                                .replace('{end}', recommendationEvidence.point.frontier_walk_forward_end_date || '—')
                                .replace('{months}', recommendationEvidence.point.frontier_walk_forward_observations ?? '—')}</p>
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
            </div>
            {researchCount > 0 && (
                <details className="workbench-drawer research-drawer">
                    <summary><span>{t('workbench_research_details')}</span><small>{t('workbench_research_count').replace('{count}', researchCount)}</small></summary>
                    <div className="drawer-content">
                        <AssetDiagnosticsPanel diagnostics={analysisResult.asset_diagnostics} />
                        {analysisResult.covariance_ablation && (
                            <div className="dashboard-card evidence-panel">
                                <div className="card-header">
                                    <h3 className="card-title">{t('covariance_ablation_title')}</h3>
                                </div>
                                <p className="panel-copy">{t('covariance_ablation_note')}</p>
                                <div className="state-notice state-neutral">
                                    {t('covariance_retain_fixed')}
                                </div>
                                <div className="mt-4 overflow-x-auto">
                                    <table className="data-table min-w-[760px]">
                                        <thead>
                                            <tr>
                                                <th>{t('ablation_segment')}</th>
                                                <th>{t('ablation_method')}</th>
                                                <th>Sharpe</th>
                                                <th>{t('walk_forward_max_dd')}</th>
                                                <th>{t('walk_forward_stability')}</th>
                                                <th>{t('shrinkage_intensity')}</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {Object.entries(analysisResult.covariance_ablation.segments).flatMap(([segment, comparison]) =>
                                                ['fixed_20', 'ledoit_wolf'].map((method) => {
                                                    const metrics = comparison[method];
                                                    return (
                                                        <tr key={`${segment}-${method}`}>
                                                            <td>{t(`ablation_${segment}`)}</td>
                                                            <td>{method === 'fixed_20' ? t('fixed_shrinkage') : 'Ledoit–Wolf'}</td>
                                                            <td>{metrics.status === 'ok' ? metrics.sharpe.toFixed(2) : t('data_insufficient')}</td>
                                                            <td>{metrics.status === 'ok' ? `${(metrics.max_drawdown * 100).toFixed(1)}%` : '—'}</td>
                                                            <td>{metrics.status === 'ok' ? `${(metrics.weight_stability * 100).toFixed(1)}%` : '—'}</td>
                                                            <td>{metrics.status === 'ok' ? `${(metrics.average_shrinkage_intensity * 100).toFixed(1)}%` : '—'}</td>
                                                        </tr>
                                                    );
                                                })
                                            )}
                                        </tbody>
                                    </table>
                                </div>
                            </div>
                        )}
                    </div>
                </details>
            )}
        </section>
    );
}
