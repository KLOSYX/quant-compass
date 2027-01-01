import React, { useEffect, useRef, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { Info } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import HistoryWindowBanner from './HistoryWindowBanner';
import {
    chartPalette, chartText, chartTooltip, escapeHtml,
    formatDD, formatMoney, formatPercentValue, formatRatio
} from '../portfolioViewUtils';

const WF_HEADERS = [
    'wf_strategy', 'walk_forward_return', 'walk_forward_vol', 'walk_forward_sharpe',
    'wf_sortino', 'walk_forward_max_dd', 'wf_worst_month', 'wf_cvar',
    'wf_final_wealth', 'wf_fees', 'wf_avg_cash', 'wf_execution_deviation'
];
const AUDIT_HEADERS = ['wf_month', 'wf_actual_position', 'wf_target_weight_change', 'wf_actual_weight_change', 'wf_transmission'];

function getStrategyChartOptions(strategy, fundNames, t) {
    const attribution = strategy?.attribution;
    const dates = attribution ? Object.keys(attribution).sort() : [];
    const first = dates.length ? attribution[dates[0]] : null;
    if (!first) return {};

    const nameOf = code => (
        code === 'Cash' ? t('current_cash')
            : code === 'PendingCash' ? t('workbench_pending_cash')
                : code === 'RiskFree' ? t('risk_free_asset') : (fundNames[code] || code)
    );
    const assetCodes = Object.keys(first);
    return {
        animation: false,
        backgroundColor: 'transparent',
        textStyle: chartText,
        color: chartPalette,
        tooltip: {
            ...chartTooltip,
            trigger: 'axis',
            axisPointer: { type: 'cross', label: { backgroundColor: '#1F2420' } },
            formatter: params => {
                if (!params?.length) return '';
                const head = `<div style="font-weight:bold;margin-bottom:8px;">${escapeHtml(params[0].axisValue)}</div>`;
                return head + params.map(item => (
                    `<div style="display:flex;justify-content:space-between;gap:16px;"><span>${item.marker} ${escapeHtml(item.seriesName)}</span><span style="font-weight:bold;">¥${formatMoney(item.value)}</span></div>`
                )).join('');
            }
        },
        legend: { data: assetCodes.map(nameOf), top: 8, type: 'scroll', pageIconColor: '#3D6B59', pageTextStyle: chartText, textStyle: { color: '#5A5E56' } },
        grid: { top: 48, left: '3%', right: '4%', bottom: '3%', containLabel: true },
        xAxis: { type: 'category', boundaryGap: false, data: dates, axisLabel: { color: '#5A5E56' }, axisLine: { lineStyle: { color: '#D8D5CC' } } },
        yAxis: { type: 'value', axisLabel: { formatter: v => `¥${formatMoney(v)}`, color: '#5A5E56' }, splitLine: { lineStyle: { color: 'rgba(28,30,27,0.08)' } } },
        series: assetCodes.map(code => ({
            name: nameOf(code), type: 'line', stack: 'Total', stackStrategy: 'all',
            showSymbol: false, areaStyle: { opacity: 0.3 }, emphasis: { focus: 'series' },
            data: dates.map(date => attribution[date][code])
        }))
    };
}

export default function BacktestSection({ strategyResult, fundNames, historyActions }) {
    const { t } = useLanguage();
    const [noteOpen, setNoteOpen] = useState(false);
    const [notePinned, setNotePinned] = useState(false);
    const noteRef = useRef(null);
    const walkForward = strategyResult.walk_forward;
    const full = walkForward?.strategies?.full_strategy;
    const categoryEntries = Object.entries(full?.average_asset_category_exposures || {}).filter(([, exp]) => exp > 0.00005);

    useEffect(() => {
        const onOutside = event => {
            if (noteRef.current && !noteRef.current.contains(event.target)) {
                setNotePinned(false);
                setNoteOpen(false);
            }
        };
        document.addEventListener('mousedown', onOutside);
        document.addEventListener('touchstart', onOutside);
        return () => {
            document.removeEventListener('mousedown', onOutside);
            document.removeEventListener('touchstart', onOutside);
        };
    }, []);

    return (
        <section className="workspace-section">
            <div className="dashboard-card backtest-card">
                <div className="card-header">
                    <h3 className="card-title">{t('backtest_compare')}</h3>
                    <div
                        className="backtest-note-tooltip"
                        ref={noteRef}
                        onMouseEnter={() => setNoteOpen(true)}
                        onMouseLeave={() => { if (!notePinned) setNoteOpen(false); }}
                    >
                        <button
                            type="button"
                            className={`backtest-note-trigger ${noteOpen ? 'active' : ''}`}
                            onClick={() => { setNotePinned(!notePinned); setNoteOpen(!notePinned); }}
                            aria-label={t('backtest_note_toggle')}
                            aria-expanded={noteOpen}
                            title={t('backtest_note_title')}
                        >
                            <Info size={14} />
                        </button>
                        <div className={`backtest-note-popover ${noteOpen ? 'show' : ''}`} role="note">
                            <div className="backtest-note-popover-title">{t('backtest_note_title')}</div>
                            {['backtest_note_lump_sum', 'backtest_note_dca', 'backtest_note_fixed_target_theory',
                                ...(strategyResult.actual_fixed_target ? ['backtest_note_fixed_target_actual'] : [])]
                                .map((key, idx) => <div key={key} className="backtest-note-line">{idx + 1}. {t(key)}</div>)}
                        </div>
                    </div>
                </div>
                <HistoryWindowBanner historyWindow={strategyResult.history_window} {...historyActions} />

                <div className="stat-grid">
                    {[
                        ['lump_sum_annual', strategyResult.lump_sum, ''],
                        ['dca_annual', strategyResult.dca, ''],
                        ['fixed_target_theory', strategyResult.ideal_fixed_target, 'stat-theory'],
                        ['fixed_target_actual', strategyResult.actual_fixed_target, 'stat-actual']
                    ].filter(([, m]) => m).map(([label, metrics, cls]) => (
                        <div key={label} className={`stat-item ${cls}`}>
                            <div className="stat-label">{t(label)}</div>
                            <div className="stat-value">{formatPercentValue(metrics.annualized_return)}</div>
                            <div className="stat-label">
                                {t('max_drawdown')}: {formatDD(metrics, 'max_drawdown_value', 'max_drawdown')}
                            </div>
                        </div>
                    ))}
                </div>

                <div className="chart-grid">
                    {[
                        ['strat_ideal_fixed_target', strategyResult.ideal_fixed_target],
                        ['strat_actual_fixed_target', strategyResult.actual_fixed_target]
                    ].filter(([, strat]) => strat?.attribution).map(([label, strat]) => (
                        <div key={label}>
                            <h4 className="chart-caption">{t(label)}</h4>
                            <ReactECharts option={getStrategyChartOptions(strat, fundNames, t)} style={{ height: 300 }} />
                        </div>
                    ))}
                </div>

                {walkForward?.status === 'ok' && (
                    <div className="audit-panel">
                        <h4 className="diagnostic-title metric-neutral">{t('executable_walk_forward_title')}</h4>
                        <p className="diagnostic-copy">{t('executable_walk_forward_note')}</p>
                        {strategyResult.history_window?.has_proxied_history && (
                            <p className="diagnostic-copy metric-warning">{t('history_wf_proxy_caveat')}</p>
                        )}
                        <p className="diagnostic-copy metric-success">{t('wf_unit_nav_basis')}</p>
                        {full?.evidence_quality?.status === 'low' && (
                            <div className="inline-alert inline-alert-warning">
                                {t('wf_low_evidence')
                                    .replace('{months}', full.evidence_quality.evaluation_months)
                                    .replace('{tail}', full.cvar_tail_observations)
                                    .replace('{downside}', full.sortino_downside_observations)}
                            </div>
                        )}
                        <div className="table-scroll-wrap" tabIndex={0} role="region" aria-label={t('executable_walk_forward_title')}>
                            <table className="data-table walk-forward-table">
                                <thead>
                                    <tr>{WF_HEADERS.map(key => <th key={key}>{t(key)}</th>)}</tr>
                                </thead>
                                <tbody>
                                    {Object.entries(walkForward.strategies).map(([name, m]) => (
                                        <tr key={name} className={name === 'full_strategy' ? 'audit-highlight' : undefined}>
                                            <th scope="row">{t(`wf_${name}`)}</th>
                                            <td>{formatPercentValue(m.annualized_return)}</td>
                                            <td>{formatPercentValue(m.annualized_volatility)}</td>
                                            <td>{formatRatio(m.sharpe)}</td>
                                            <td>{formatRatio(m.sortino)}</td>
                                            <td>{formatPercentValue(m.max_drawdown)}</td>
                                            <td>{formatPercentValue(m.worst_month)}</td>
                                            <td>{formatPercentValue(m.cvar_loss)}</td>
                                            <td>¥{m.final_wealth.toFixed(2)}</td>
                                            <td>¥{m.total_transaction_fees.toFixed(2)}</td>
                                            <td>{formatPercentValue(m.average_cash_exposure)}</td>
                                            <td>{formatPercentValue(m.average_execution_deviation)}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>

                        {full && (
                            <>
                                <div className="audit-evidence-grid">
                                    <div className="diagnostic-card diagnostic-info">
                                        <h5 className="diagnostic-title">{t('wf_frontier_transmission_title')}</h5>
                                        <p className="diagnostic-copy">
                                            {t('wf_avg_target_change')}: {formatPercentValue(full.average_frontier_target_weight_change)}
                                            {' · '}{t('wf_avg_actual_change')}: {formatPercentValue(full.average_actual_basket_weight_change)}
                                            {' · '}{t('wf_avg_transmission')}: {formatPercentValue(full.average_frontier_change_transmission)}
                                        </p>
                                    </div>
                                    <div className="diagnostic-card diagnostic-success">
                                        <h5 className="diagnostic-title">{t('wf_avg_category_exposure')}</h5>
                                        <p className="diagnostic-copy diagnostic-list">
                                            {categoryEntries.map(([cat, exp]) => <span key={cat}>{t(`asset_category_${cat}`)} {formatPercentValue(exp)}</span>)}
                                        </p>
                                    </div>
                                </div>
                                <details className="workbench-drawer audit-details">
                                    <summary>{t('wf_monthly_audit')}</summary>
                                    <div className="audit-details-scroll">
                                        <table className="data-table walk-forward-table">
                                            <thead>
                                                <tr>{AUDIT_HEADERS.map(key => <th key={key}>{t(key)}</th>)}</tr>
                                            </thead>
                                            <tbody>
                                                {(full.data_access_audit || []).map(month => (
                                                    <tr key={month.realized_date}>
                                                        <td>{month.realized_date?.slice(0, 7)}</td>
                                                        <td>{formatPercentValue(month.actual_fund_position)}</td>
                                                        <td>{formatPercentValue(month.frontier_target_weight_change)}</td>
                                                        <td>{formatPercentValue(month.actual_basket_weight_change)}</td>
                                                        <td>{formatPercentValue(month.frontier_change_transmission)}</td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>
                                </details>
                            </>
                        )}

                        {walkForward.covariance_ablation && (
                            <details className="workbench-drawer audit-details">
                                <summary>{t('complete_covariance_ablation')}</summary>
                                <div className="drawer-content">
                                    <p className="diagnostic-copy">{t('complete_covariance_ablation_note')}</p>
                                    <div className="diagnostic-copy diagnostic-list">
                                        {Object.entries(walkForward.covariance_ablation.segments).map(([seg, cmp]) => (
                                            <span key={seg}>
                                                {t(`ablation_${seg}`)}:
                                                {cmp.fixed_20.status === 'ok' && cmp.ledoit_wolf.status === 'ok'
                                                    ? ` 20% ${cmp.fixed_20.sharpe.toFixed(2)} / LW ${cmp.ledoit_wolf.sharpe.toFixed(2)} · DD ${(cmp.fixed_20.max_drawdown * 100).toFixed(1)}%/${(cmp.ledoit_wolf.max_drawdown * 100).toFixed(1)}%`
                                                    : ` ${t('data_insufficient')}`}
                                            </span>
                                        ))}
                                    </div>
                                    <div className="diagnostic-copy metric-violet">{t('covariance_retain_fixed')}</div>
                                </div>
                            </details>
                        )}
                    </div>
                )}

                {walkForward?.status === 'insufficient_data' && (
                    <div className="inline-alert inline-alert-warning audit-panel">
                        {t('wf_insufficient_data')}
                    </div>
                )}
            </div>
        </section>
    );
}
