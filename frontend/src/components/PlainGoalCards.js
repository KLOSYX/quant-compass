import React, { useEffect, useState } from 'react';
import { Check, ChevronDown, Info, ShieldAlert } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { sameTargetSnapshot } from '../TargetChangePreview';
import {
    categoryLabel, categorySlicesFromPoint, formatLedgerAmount,
    formatOptionalPercent, formatPercentValue, formatRatio
} from '../portfolioViewUtils';
import { AllocationBar } from './ui';

const formatCiRange = (low, high) => (
    low != null && high != null && Number.isFinite(Number(low)) && Number.isFinite(Number(high))
        ? `${formatPercentValue(low, 2)} ~ ${formatPercentValue(high, 2)}` : '—'
);

const getCategoryRows = riskAudit => {
    const raw = riskAudit?.category_contributions;
    if (!raw) return [];
    return Array.isArray(raw) ? raw : Object.entries(raw).map(([category, row]) => ({ category, ...row }));
};

function getGrowthStressLoss(candidate) {
    if (Number.isFinite(candidate?.growth_down_15?.loss_per_100k)) return candidate.growth_down_15.loss_per_100k;
    const scenarios = candidate?.risk_audit?.deterministic_stress_scenarios;
    const list = Array.isArray(scenarios) ? scenarios : Object.values(scenarios || {});
    const exact = list.find(item => item?.id === 'growth_down_15');
    if (Number.isFinite(Number(exact?.loss_per_100k))) return Number(exact.loss_per_100k);
    const losses = list.map(item => Number(item?.loss_per_100k)).filter(v => Number.isFinite(v) && v >= 0);
    return losses.length ? Math.max(...losses) : null;
}

const resolveText = (t, key, fallbackKey) => {
    const value = t(key);
    if (value !== key) return value;
    if (fallbackKey) {
        const fb = t(fallbackKey);
        if (fb !== fallbackKey) return fb;
    }
    return null;
};

export default function PlainGoalCards({ targetCandidates, selectedPoint, hasConfirmedTarget, fundNames, fundAssetCategories, onSelectCandidate }) {
    const { t } = useLanguage();
    const [stressLossInput, setStressLossInput] = useState('');
    useEffect(() => { setStressLossInput(''); }, [targetCandidates]);

    const candidatesMap = targetCandidates?.candidates;
    if (!candidatesMap || !Object.keys(candidatesMap).length) return null;

    const preferredOrder = Array.isArray(targetCandidates?.primary_candidate_ids)
        ? targetCandidates.primary_candidate_ids : Object.keys(candidatesMap);
    const orderedIds = [
        ...preferredOrder.filter(id => candidatesMap[id]),
        ...Object.keys(candidatesMap).filter(id => !preferredOrder.includes(id))
    ].filter(id => Object.keys(candidatesMap[id]?.weights || {}).length > 0);
    if (!orderedIds.length) return null;

    const allocationPath = targetCandidates?.allocation_path;
    const defaultId = targetCandidates?.default_candidate_id ?? null;
    const firstCand = candidatesMap[orderedIds[0]];
    const windowMonths = allocationPath?.window_months ?? firstCand?.window_months;
    const windowStart = allocationPath?.window_start ?? firstCand?.window_start;
    const windowEnd = allocationPath?.window_end ?? firstCand?.window_end;
    const windowDisclaimer = windowMonths > 0 && windowStart && windowEnd
        ? t('goal_window_disclaimer').replace('{months}', String(windowMonths)).replace('{start}', windowStart).replace('{end}', windowEnd)
        : t('goal_window_disclaimer_short');

    const hasGrowthAssets = Boolean(
        allocationPath?.blocks?.G?.codes?.length > 0
        || (!allocationPath?.blocks && orderedIds.some(id => Number(candidatesMap[id]?.growth_share) > 0))
    );
    const parsedStress = stressLossInput.trim() === '' ? null : Number(stressLossInput);
    const hasStressAnswer = parsedStress !== null && Number.isFinite(parsedStress) && parsedStress >= 0;
    const alphaHat = hasStressAnswer ? Math.max(0, Math.min(1, parsedStress / 15000)) : null;

    let closestId = null;
    if (alphaHat !== null) {
        let bestDiff = Infinity;
        for (const id of orderedIds) {
            const share = candidatesMap[id]?.growth_share;
            if (Number.isFinite(share) && Math.abs(share - alphaHat) < bestDiff - 1e-12) {
                bestDiff = Math.abs(share - alphaHat);
                closestId = id;
            }
        }
    }
    const poolNotes = Array.isArray(targetCandidates?.pool_notes) ? targetCandidates.pool_notes : [];

    return (
        <div className="plain-goal-section">
            <div className="plain-goal-header">
                <div className="plain-goal-header-row">
                    <h4>{t('goal_candidates_heading')}</h4>
                    <span className="ledger-pill goal-window-pill" data-testid="goal-window-disclaimer">{windowDisclaimer}</span>
                </div>
                <p className="panel-copy">{t('goal_candidates_subtitle')}</p>
            </div>

            {hasGrowthAssets && (
                <div className="goal-stress-question" data-testid="stress-comfort-question">
                    <label htmlFor="goal-stress-loss-input" className="form-label">{t('goal_stress_question_label')}</label>
                    <p className="field-help">{t('goal_stress_question_help')}</p>
                    <div className="goal-stress-input-row">
                        <div className="currency-input-wrap">
                            <span className="currency-prefix" aria-hidden="true">¥</span>
                            <input
                                id="goal-stress-loss-input"
                                type="number"
                                className="form-input"
                                min="0"
                                max="15000"
                                step="500"
                                placeholder={t('goal_stress_question_placeholder')}
                                value={stressLossInput}
                                onChange={e => setStressLossInput(e.target.value)}
                            />
                        </div>
                        {stressLossInput !== '' && (
                            <button type="button" className="text-link-btn" onClick={() => setStressLossInput('')}>
                                {t('goal_stress_question_clear')}
                            </button>
                        )}
                    </div>
                </div>
            )}

            <div className={`plain-goal-grid${orderedIds.length === 3 ? ' is-trio' : ''}`}>
                {orderedIds.map(id => {
                    const candidate = candidatesMap[id];
                    const isClosest = closestId === id;
                    const isRecommended = !hasStressAnswer && defaultId !== null && id === defaultId;
                    const isCurrent = hasConfirmedTarget && sameTargetSnapshot(candidate, selectedPoint);
                    const slices = categorySlicesFromPoint(candidate, fundAssetCategories, t);
                    const categoryRows = getCategoryRows(candidate.risk_audit);
                    const concentratedRow = categoryRows.find(row => row?.high_concentration);
                    const worstMonth = candidate.worst_month || candidate.risk_audit?.worst_historical_months?.[0] || null;
                    const growthLoss = getGrowthStressLoss(candidate);
                    const title = resolveText(t, `goal_cand_${id}_title`, `candidate_${id}`) || id;
                    const desc = resolveText(t, `goal_cand_${id}_desc`);

                    return (
                        <article
                            key={id}
                            data-testid={`goal-card-${id}`}
                            className={`plain-goal-card${isCurrent ? ' is-current' : ''}${isClosest ? ' is-closest' : ''}${isRecommended ? ' is-recommended' : ''}`}
                        >
                            <div className="plain-goal-card-head">
                                <h5>{title}</h5>
                                <div className="plain-goal-badges">
                                    {isClosest && <span className="ledger-pill ledger-pill-accent" data-testid="goal-closest-badge">{t('goal_candidate_closest_badge')}</span>}
                                    {isRecommended && <span className="ledger-pill ledger-pill-accent">{t('goal_candidate_recommended_badge')}</span>}
                                    {isCurrent && (
                                        <span className="ledger-pill ledger-pill-success">
                                            <Check size={12} aria-hidden="true" />
                                            {t('goal_candidate_current_badge')}
                                        </span>
                                    )}
                                </div>
                            </div>
                            {desc && <p className="plain-goal-desc">{desc}</p>}
                            <AllocationBar slices={slices} compact digits={0} />

                            <div className="plain-goal-risk-box">
                                <div className="plain-risk-row"><span>{t('goal_metric_cagr')}</span><strong>{formatOptionalPercent(candidate.cagr, 2)}</strong></div>
                                <div className="plain-risk-row"><span>{t('goal_metric_mdd')}</span><strong>{formatOptionalPercent(candidate.max_drawdown, 2)}</strong></div>
                                <div className="plain-risk-row">
                                    <span>{t('goal_metric_worst_month')}{worstMonth?.month ? ` (${worstMonth.month})` : ''}</span>
                                    <strong>{formatOptionalPercent(worstMonth?.portfolio_return ?? worstMonth?.return, 1)}</strong>
                                </div>
                                {growthLoss !== null && (
                                    <div className="plain-risk-row">
                                        <span>{t('goal_metric_growth_down_15')}</span>
                                        <strong>{t('goal_metric_growth_down_15_value').replace('{amount}', `¥${formatLedgerAmount(growthLoss)}`)}</strong>
                                    </div>
                                )}
                                {concentratedRow && (
                                    <p className="plain-risk-warn">
                                        <ShieldAlert size={14} aria-hidden="true" />
                                        {t('goal_candidate_concentration_note').replace('{category}', categoryLabel(concentratedRow.category, t))}
                                    </p>
                                )}
                                {candidate.warnings?.map(reason => (
                                    <p className="plain-risk-warn" key={reason}>
                                        <ShieldAlert size={14} aria-hidden="true" />
                                        {resolveText(t, `candidate_warning_${reason}`) || reason}
                                    </p>
                                ))}
                            </div>

                            <details className="plain-weights-disclosure">
                                <summary>
                                    <span>{t('goal_candidate_expand_details')}</span>
                                    <ChevronDown size={14} aria-hidden="true" />
                                </summary>
                                <div className="plain-card-details-body">
                                    <dl className="plain-stat-list">
                                        {[
                                            ['goal_metric_annualized_mean', formatOptionalPercent(candidate.annualized_mean ?? candidate.return, 2)],
                                            ['goal_metric_nw_ci', formatCiRange(candidate.mean_ci_low, candidate.mean_ci_high)],
                                            ['goal_metric_volatility', formatOptionalPercent(candidate.volatility ?? candidate.risk, 2)],
                                            ['goal_metric_sharpe', Number.isFinite(candidate.sharpe) ? formatRatio(candidate.sharpe, 2) : '—']
                                        ].map(([labelKey, val]) => (
                                            <div key={labelKey}><dt>{t(labelKey)}</dt><dd>{val}</dd></div>
                                        ))}
                                    </dl>

                                    {categoryRows.length > 0 && (
                                        <div className="plain-detail-subblock">
                                            <h6>{t('goal_metric_category_risk_title')}</h6>
                                            <ul className="plain-weights-list">
                                                {categoryRows.map(row => (
                                                    <li key={row.category}>
                                                        <span>{categoryLabel(row.category, t)}</span>
                                                        <strong>{formatOptionalPercent(row.variance_contribution, 1)}</strong>
                                                    </li>
                                                ))}
                                            </ul>
                                        </div>
                                    )}

                                    <div className="plain-detail-subblock">
                                        <h6>{t('goal_metric_fund_weights_title')}</h6>
                                        <ul className="plain-weights-list">
                                            {Object.entries(candidate.weights || {})
                                                .filter(([, w]) => w > 1e-6)
                                                .sort((a, b) => b[1] - a[1])
                                                .map(([code, weight]) => (
                                                    <li key={code}>
                                                        <span>{code === 'RiskFree' ? t('risk_free_asset') : (fundNames[code] || code)}</span>
                                                        <strong>{formatPercentValue(weight, 1)}</strong>
                                                    </li>
                                                ))}
                                        </ul>
                                    </div>

                                    <div className="plain-disclosure-notes">
                                        <p>{t('goal_disclosure_flat_erc')}</p>
                                        <p>{t('goal_disclosure_erc_mv')}</p>
                                    </div>
                                </div>
                            </details>

                            <button
                                type="button"
                                className={isCurrent ? 'btn btn-secondary' : 'btn btn-primary'}
                                disabled={isCurrent}
                                onClick={() => onSelectCandidate(candidate)}
                            >
                                {t(isCurrent ? 'goal_candidate_selected_cta' : 'goal_candidate_select_cta')}
                            </button>
                        </article>
                    );
                })}
            </div>

            {poolNotes.length > 0 && (
                <div className="goal-pool-notes" data-testid="goal-pool-notes">
                    {poolNotes.map(code => (
                        <p key={code} className="goal-pool-note-item">
                            <Info size={14} aria-hidden="true" />
                            <span>{resolveText(t, `pool_note_${code}`) || code}</span>
                        </p>
                    ))}
                </div>
            )}
        </div>
    );
}
