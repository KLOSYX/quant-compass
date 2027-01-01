import React, { useEffect, useState } from 'react';
import { SlidersHorizontal } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { sameTargetSnapshot } from '../TargetChangePreview';
import {
    categorySlicesFromPoint, formatLedgerAmount, formatOptionalPercent, formatPercentValue
} from '../portfolioViewUtils';
import { AllocationBar } from './ui';

function pickInitialIndex(points) {
    if (!points?.length) return 0;
    const mid = points.findIndex(pt => Math.abs((pt.s ?? -1) - 1.5) < 1e-6);
    return mid >= 0 ? mid : Math.floor((points.length - 1) / 2);
}

function getSegmentLabel(point, segments, t) {
    if (segments.includes('L_to_G')) return t('goal_slider_seg_lg');
    if (segments.includes('L_to_B') && (!segments.includes('B_to_G') || (point?.s ?? 0) < 1 - 1e-9)) {
        return t('goal_slider_seg_lb');
    }
    return t('goal_slider_seg_bg');
}

function getEndpoints(segments, t) {
    const keys = [];
    if (segments.includes('L_to_B') || segments.includes('L_to_G')) keys.push('goal_slider_endpoint_l');
    if (segments.includes('L_to_B') || segments.includes('B_to_G')) keys.push('goal_slider_endpoint_b');
    if (segments.includes('B_to_G') || segments.includes('L_to_G') || !keys.length) keys.push('goal_slider_endpoint_g');
    return keys.map(t);
}

export default function AllocationPathSlider({ allocationPath, selectedPoint, hasConfirmedTarget, fundNames, fundAssetCategories, onSelectPoint }) {
    const { t } = useLanguage();
    const points = allocationPath?.points;
    const [index, setIndex] = useState(() => pickInitialIndex(points));
    useEffect(() => { setIndex(pickInitialIndex(points)); }, [allocationPath, points]);
    if (!Array.isArray(points) || points.length <= 1) return null;

    const safeIndex = Math.max(0, Math.min(points.length - 1, index));
    const currentPoint = points[safeIndex];
    const segments = allocationPath?.segments || [];
    const slices = categorySlicesFromPoint(currentPoint, fundAssetCategories, t);
    const isCurrent = hasConfirmedTarget && sameTargetSnapshot(currentPoint, selectedPoint);
    const growthLoss = currentPoint?.growth_down_15?.loss_per_100k;
    const worstMonth = currentPoint?.worst_month;
    const hasGrowthSegment = segments.includes('B_to_G') || segments.includes('L_to_G');
    const segLabel = getSegmentLabel(currentPoint, segments, t);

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
                <span className="ledger-pill">{segLabel}</span>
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
                    aria-valuetext={hasGrowthSegment ? `${t('goal_slider_growth_share')} ${formatOptionalPercent(currentPoint.growth_share, 0)}` : segLabel}
                    onChange={e => setIndex(Number(e.target.value))}
                />
                <div className="allocation-slider-ticks" aria-hidden="true">
                    {getEndpoints(segments, t).map(label => <span key={label}>{label}</span>)}
                </div>
            </div>

            <div className="allocation-slider-preview">
                <AllocationBar slices={slices} compact digits={0} />
                <div className="allocation-slider-metrics">
                    {hasGrowthSegment && (
                        <div><span>{t('goal_slider_growth_share')}</span><strong>{formatOptionalPercent(currentPoint.growth_share, 0)}</strong></div>
                    )}
                    <div><span>{t('goal_metric_cagr')}</span><strong>{formatOptionalPercent(currentPoint.cagr, 2)}</strong></div>
                    <div><span>{t('goal_metric_mdd')}</span><strong>{formatOptionalPercent(currentPoint.max_drawdown, 2)}</strong></div>
                    <div>
                        <span>{t('goal_metric_worst_month')}{worstMonth?.month ? ` (${worstMonth.month})` : ''}</span>
                        <strong>{formatOptionalPercent(worstMonth?.portfolio_return, 1)}</strong>
                    </div>
                    {Number.isFinite(growthLoss) && (
                        <div>
                            <span>{t('goal_metric_growth_down_15')}</span>
                            <strong>{t('goal_metric_growth_down_15_value').replace('{amount}', `¥${formatLedgerAmount(growthLoss)}`)}</strong>
                        </div>
                    )}
                </div>

                <ul className="plain-weights-list allocation-slider-weights">
                    {Object.entries(currentPoint.weights || {})
                        .filter(([, w]) => w > 1e-6)
                        .sort((a, b) => b[1] - a[1])
                        .map(([code, weight]) => (
                            <li key={code}>
                                <span>{code === 'RiskFree' ? t('risk_free_asset') : (fundNames[code] || code)}</span>
                                <strong>{formatPercentValue(weight, 1)}</strong>
                            </li>
                        ))}
                </ul>

                <div className="allocation-slider-actions">
                    <button type="button" className={isCurrent ? 'btn btn-secondary' : 'btn btn-primary'} disabled={isCurrent} onClick={() => onSelectPoint(currentPoint)}>
                        {t(isCurrent ? 'goal_slider_selected_cta' : 'goal_slider_select_cta')}
                    </button>
                </div>
            </div>
        </section>
    );
}
