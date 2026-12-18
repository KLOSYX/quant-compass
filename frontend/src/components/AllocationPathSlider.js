import React, { useEffect, useState } from 'react';
import { SlidersHorizontal } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { sameTargetSnapshot } from '../TargetChangePreview';
import { formatPercentValue } from '../portfolioViewUtils';
import { chartPalette } from './workbenchChartTheme';
import {
    categorySlicesFromPoint,
    formatLedgerAmount,
    formatOptionalPercent
} from './PlainGoalCards';

function pickInitialIndex(points) {
    if (!points?.length) return 0;
    const midBalanced = points.findIndex(pt => Math.abs((pt.s ?? -1) - 1.5) < 1e-6);
    if (midBalanced >= 0) return midBalanced;
    return Math.floor((points.length - 1) / 2);
}

function getSegmentLabel(point, segments, t) {
    if (segments.includes('L_to_G')) return t('goal_slider_seg_lg');
    if (segments.includes('L_to_B') && segments.includes('B_to_G')) {
        return (point?.s ?? 0) < 1 - 1e-9 ? t('goal_slider_seg_lb') : t('goal_slider_seg_bg');
    }
    if (segments.includes('L_to_B')) return t('goal_slider_seg_lb');
    return t('goal_slider_seg_bg');
}

function getEndpoints(segments, t) {
    if (segments.includes('L_to_B') && segments.includes('B_to_G')) {
        return [t('goal_slider_endpoint_l'), t('goal_slider_endpoint_b'), t('goal_slider_endpoint_g')];
    }
    if (segments.includes('L_to_G')) {
        return [t('goal_slider_endpoint_l'), t('goal_slider_endpoint_g')];
    }
    if (segments.includes('L_to_B')) {
        return [t('goal_slider_endpoint_l'), t('goal_slider_endpoint_b')];
    }
    return [t('goal_slider_endpoint_b'), t('goal_slider_endpoint_g')];
}

export default function AllocationPathSlider({
    allocationPath,
    selectedPoint,
    hasConfirmedTarget,
    fundNames,
    fundAssetCategories,
    onSelectPoint
}) {
    const { t } = useLanguage();
    const points = allocationPath?.points;
    const [index, setIndex] = useState(() => pickInitialIndex(points));

    useEffect(() => {
        setIndex(pickInitialIndex(points));
    }, [allocationPath, points]);

    if (!Array.isArray(points) || points.length <= 1) return null;

    const safeIndex = Math.max(0, Math.min(points.length - 1, index));
    const currentPoint = points[safeIndex];
    const segments = allocationPath?.segments || [];
    const endpoints = getEndpoints(segments, t);
    const slices = categorySlicesFromPoint(currentPoint, fundAssetCategories, t);
    const isCurrent = hasConfirmedTarget && sameTargetSnapshot(currentPoint, selectedPoint);
    const growthLoss = currentPoint?.growth_down_15?.loss_per_100k;
    const worstMonth = currentPoint?.worst_month;
    const hasGrowthSegment = segments.includes('B_to_G') || segments.includes('L_to_G');

    return (
        <section className="allocation-slider-card" data-testid="allocation-path-slider" aria-labelledby="allocation-slider-heading">
            <div className="allocation-slider-head">
                <div>
                    <h4 id="allocation-slider-heading">
                        <SlidersHorizontal size={15} aria-hidden="true" />
                        {t('goal_slider_heading')}
                    </h4>
                    <p className="panel-copy">{t('goal_slider_subtitle')}</p>
                </div>
                <span className="ledger-pill">{getSegmentLabel(currentPoint, segments, t)}</span>
            </div>

            <div className="allocation-slider-control">
                <input
                    type="range"
                    className="allocation-range-input"
                    min={0}
                    max={points.length - 1}
                    step={1}
                    value={safeIndex}
                    aria-label={t('goal_slider_aria')}
                    aria-valuetext={
                        hasGrowthSegment
                            ? `${t('goal_slider_growth_share')} ${formatOptionalPercent(currentPoint.growth_share, 0)}`
                            : getSegmentLabel(currentPoint, segments, t)
                    }
                    onChange={e => setIndex(Number(e.target.value))}
                />
                <div className="allocation-slider-ticks" aria-hidden="true">
                    {endpoints.map(label => <span key={label}>{label}</span>)}
                </div>
            </div>

            <div className="allocation-slider-preview">
                <div className="category-bar-track" aria-hidden="true">
                    {slices.map((slice, idx) => (
                        <span
                            key={slice.key}
                            style={{
                                width: formatPercentValue(slice.weight, 4),
                                backgroundColor: chartPalette[idx % chartPalette.length]
                            }}
                        />
                    ))}
                </div>
                <ul className="category-bar-legend compact">
                    {slices.map((slice, idx) => (
                        <li key={slice.key}>
                            <span
                                className="legend-swatch"
                                style={{ backgroundColor: chartPalette[idx % chartPalette.length] }}
                            />
                            <span>{slice.label}</span>
                            <strong>{formatPercentValue(slice.weight, 0)}</strong>
                        </li>
                    ))}
                </ul>

                <div className="allocation-slider-metrics">
                    {hasGrowthSegment && (
                        <div>
                            <span>{t('goal_slider_growth_share')}</span>
                            <strong>{formatOptionalPercent(currentPoint.growth_share, 0)}</strong>
                        </div>
                    )}
                    <div>
                        <span>{t('goal_metric_cagr')}</span>
                        <strong>{formatOptionalPercent(currentPoint.cagr, 2)}</strong>
                    </div>
                    <div>
                        <span>{t('goal_metric_mdd')}</span>
                        <strong>{formatOptionalPercent(currentPoint.max_drawdown, 2)}</strong>
                    </div>
                    <div>
                        <span>
                            {t('goal_metric_worst_month')}
                            {worstMonth?.month ? ` (${worstMonth.month})` : ''}
                        </span>
                        <strong>{formatOptionalPercent(worstMonth?.portfolio_return, 1)}</strong>
                    </div>
                    {Number.isFinite(growthLoss) && (
                        <div>
                            <span>{t('goal_metric_growth_down_15')}</span>
                            <strong>
                                {t('goal_metric_growth_down_15_value').replace('{amount}', `¥${formatLedgerAmount(growthLoss)}`)}
                            </strong>
                        </div>
                    )}
                </div>

                <ul className="plain-weights-list allocation-slider-weights">
                    {Object.entries(currentPoint.weights || {})
                        .filter(([, weight]) => weight > 1e-6)
                        .sort((a, b) => b[1] - a[1])
                        .map(([code, weight]) => (
                            <li key={code}>
                                <span>{code === 'RiskFree' ? t('risk_free_asset') : (fundNames[code] || code)}</span>
                                <strong>{formatPercentValue(weight, 1)}</strong>
                            </li>
                        ))}
                </ul>

                <div className="allocation-slider-actions">
                    <button
                        type="button"
                        className={isCurrent ? 'btn btn-secondary' : 'btn btn-primary'}
                        disabled={isCurrent}
                        onClick={() => onSelectPoint(currentPoint)}
                    >
                        {isCurrent ? t('goal_slider_selected_cta') : t('goal_slider_select_cta')}
                    </button>
                </div>
            </div>
        </section>
    );
}
