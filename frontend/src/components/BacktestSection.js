import React, { useEffect, useRef, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { Info } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import HistoryWindowBanner from './HistoryWindowBanner';
import { formatDD, formatMoney, formatPercentValue, formatRatio } from '../portfolioViewUtils';
import { chartPalette, chartText, chartTooltip } from './workbenchChartTheme';

const escapeHtml = value => String(value ?? '')
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');

function getStrategyChartOptions(strategy, fundNames, t) {
    const attributionData = strategy?.attribution;
    if (!attributionData) return {};

    const dates = Object.keys(attributionData).sort();
    if (dates.length === 0) return {};

    const firstDateData = attributionData[dates[0]];
    if (!firstDateData) return {};

    const assetCodes = Object.keys(firstDateData);

    const getAssetName = (code) => {
        if (code === 'Cash') {
            return t('current_cash');
        }
        if (code === 'PendingCash') {
            return t('workbench_pending_cash');
        }
        if (code === 'RiskFree') {
            return t('risk_free_asset');
        }
        if (fundNames[code]) {
            return fundNames[code];
        }
        return code;
    };

    const series = assetCodes.map(code => ({
        name: getAssetName(code),
        type: 'line',
        stack: 'Total',
        stackStrategy: 'all',
        showSymbol: false,
        areaStyle: { opacity: 0.3 },
        emphasis: { focus: 'series' },
        data: dates.map(date => attributionData[date][code])
    }));

    return {
        animation: false,
        backgroundColor: 'transparent',
        textStyle: chartText,
        color: chartPalette,
        tooltip: {
            ...chartTooltip,
            trigger: 'axis',
            axisPointer: { type: 'cross', label: { backgroundColor: '#1F2420' } },
            formatter: (params) => {
                if (!params || params.length === 0) return '';
                let result = `<div style="font-weight:bold;margin-bottom:8px;">${escapeHtml(params[0].axisValue)}</div>`;
                params.forEach(item => {
                    const value = formatMoney(item.value);
                    result += `<div style="display:flex;justify-content:space-between;gap:16px;"><span>${item.marker} ${escapeHtml(item.seriesName)}</span><span style="font-weight:bold;">¥${value}</span></div>`;
                });
                return result;
            }
        },
        legend: { data: assetCodes.map(code => getAssetName(code)), top: 8, type: 'scroll', pageIconColor: '#3D6B59', pageTextStyle: chartText, textStyle: { color: '#5A5E56' } },
        grid: { top: 48, left: '3%', right: '4%', bottom: '3%', containLabel: true },
        xAxis: { type: 'category', boundaryGap: false, data: dates, axisLabel: { color: '#5A5E56' }, axisLine: { lineStyle: { color: '#D8D5CC' } } },
        yAxis: {
            type: 'value',
            axisLabel: {
                formatter: (value) => `¥${formatMoney(value)}`,
                color: '#5A5E56'
            },
            splitLine: { lineStyle: { color: 'rgba(28,30,27,0.08)' } }
        },
        series
    };
}

export default function BacktestSection({ strategyResult, fundNames, historyActions }) {
    const { t } = useLanguage();
    const [showBacktestNote, setShowBacktestNote] = useState(false);
    const [backtestNotePinned, setBacktestNotePinned] = useState(false);
    const backtestNoteRef = useRef(null);
    const walkForward = strategyResult.walk_forward;
    const full = walkForward?.strategies?.full_strategy;
    const categoryEntries = Object.entries(full?.average_asset_category_exposures || {})
        .filter(([, exposure]) => exposure > 0.00005);

    useEffect(() => {
        const handleClickOutside = (event) => {
            if (!backtestNoteRef.current || backtestNoteRef.current.contains(event.target)) return;
            setBacktestNotePinned(false);
            setShowBacktestNote(false);
        };
        document.addEventListener('mousedown', handleClickOutside);
        document.addEventListener('touchstart', handleClickOutside);
        return () => {
            document.removeEventListener('mousedown', handleClickOutside);
            document.removeEventListener('touchstart', handleClickOutside);
        };
    }, []);

    const toggleBacktestNote = () => {
        if (backtestNotePinned) {
            setBacktestNotePinned(false);
            setShowBacktestNote(false);
            return;
        }
        setBacktestNotePinned(true);
        setShowBacktestNote(true);
    };


    return (
        <section className="workspace-section">
            <div className="dashboard-card backtest-card">
                <div className="card-header">
                    <h3 className="card-title">{t('backtest_compare')}</h3>
                    <div
                        className="backtest-note-tooltip"
                        ref={backtestNoteRef}
                        onMouseEnter={() => setShowBacktestNote(true)}
                        onMouseLeave={() => {
                            if (!backtestNotePinned) setShowBacktestNote(false);
                        }}
                    >
                        <button
                            type="button"
                            className={`backtest-note-trigger ${showBacktestNote ? 'active' : ''}`}
                            onClick={toggleBacktestNote}
                            aria-label={t('backtest_note_toggle')}
                            aria-expanded={showBacktestNote}
                            title={t('backtest_note_title')}
                        >
                            <Info size={14} />
                        </button>
                        <div className={`backtest-note-popover ${showBacktestNote ? 'show' : ''}`} role="note">
                            <div className="backtest-note-popover-title">{t('backtest_note_title')}</div>
                            <div className="backtest-note-line">1. {t('backtest_note_lump_sum')}</div>
                            <div className="backtest-note-line">2. {t('backtest_note_dca')}</div>
                            <div className="backtest-note-line">3. {t('backtest_note_fixed_target_theory')}</div>
                            {strategyResult.actual_fixed_target && (
                                <div className="backtest-note-line">4. {t('backtest_note_fixed_target_actual')}</div>
                            )}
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
                    ].filter(([, metrics]) => metrics).map(([label, metrics, className]) => (
                        <div key={label} className={`stat-item ${className}`}>
                            <div className="stat-label">{t(label)}</div>
                            <div className="stat-value">{formatPercentValue(metrics.annualized_return)}</div>
                            <div className="text-xs text-slate-500 mt-1">
                                {t('max_drawdown')}: {formatDD(metrics, 'max_drawdown_value', 'max_drawdown')}
                            </div>
                        </div>
                    ))}
                </div>

                <div className="chart-grid">
                    {[
                        ['strat_ideal_fixed_target', strategyResult.ideal_fixed_target],
                        ['strat_actual_fixed_target', strategyResult.actual_fixed_target]
                    ].filter(([, strategy]) => strategy?.attribution).map(([label, strategy]) => (
                        <div key={label}>
                            <h4 className="chart-caption">{t(label)}</h4>
                            <ReactECharts option={getStrategyChartOptions(strategy, fundNames, t)} style={{ height: 300 }} />
                        </div>
                    ))}
                </div>

                {walkForward?.status === 'ok' && (
                    <div className="audit-panel">
                        <h4 className="text-lg font-semibold text-sky-400 mb-2">{t('executable_walk_forward_title')}</h4>
                        <p className="text-xs text-slate-400 mb-2">{t('executable_walk_forward_note')}</p>
                        {strategyResult.history_window?.has_proxied_history && (
                            <p className="text-xs text-amber-300 mb-2">{t('history_wf_proxy_caveat')}</p>
                        )}
                        <p className="text-xs text-emerald-300 mb-4">{t('wf_unit_nav_basis')}</p>
                        {full?.evidence_quality?.status === 'low' && (
                            <div className="mb-4 rounded-lg border border-amber-500/40 bg-amber-900/10 p-3 text-xs text-amber-200">
                                {t('wf_low_evidence')
                                    .replace('{months}', full.evidence_quality.evaluation_months)
                                    .replace('{tail}', full.cvar_tail_observations)
                                    .replace('{downside}', full.sortino_downside_observations)}
                            </div>
                        )}
                        <div className="table-scroll-wrap" tabIndex={0} role="region" aria-label={t('executable_walk_forward_title')}>
                            <table className="data-table walk-forward-table">
                                <thead>
                                    <tr>
                                        <th>{t('wf_strategy')}</th>
                                        <th>{t('walk_forward_return')}</th>
                                        <th>{t('walk_forward_vol')}</th>
                                        <th>{t('walk_forward_sharpe')}</th>
                                        <th>{t('wf_sortino')}</th>
                                        <th>{t('walk_forward_max_dd')}</th>
                                        <th>{t('wf_worst_month')}</th>
                                        <th>{t('wf_cvar')}</th>
                                        <th>{t('wf_final_wealth')}</th>
                                        <th>{t('wf_fees')}</th>
                                        <th>{t('wf_avg_cash')}</th>
                                        <th>{t('wf_execution_deviation')}</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {Object.entries(walkForward.strategies).map(([name, metrics]) => (
                                        <tr key={name} className={name === 'full_strategy' ? 'audit-highlight' : undefined}>
                                            <th scope="row">{t(`wf_${name}`)}</th>
                                            <td>{formatPercentValue(metrics.annualized_return)}</td>
                                            <td>{formatPercentValue(metrics.annualized_volatility)}</td>
                                            <td>{formatRatio(metrics.sharpe)}</td>
                                            <td>{formatRatio(metrics.sortino)}</td>
                                            <td>{formatPercentValue(metrics.max_drawdown)}</td>
                                            <td>{formatPercentValue(metrics.worst_month)}</td>
                                            <td>{formatPercentValue(metrics.cvar_loss)}</td>
                                            <td>¥{metrics.final_wealth.toFixed(2)}</td>
                                            <td>¥{metrics.total_transaction_fees.toFixed(2)}</td>
                                            <td>{formatPercentValue(metrics.average_cash_exposure)}</td>
                                            <td>{formatPercentValue(metrics.average_execution_deviation)}</td>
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
                                            {categoryEntries.map(([category, exposure]) => (
                                                <span key={category}>{t(`asset_category_${category}`)} {formatPercentValue(exposure)}</span>
                                            ))}
                                        </p>
                                    </div>
                                </div>
                                <details className="workbench-drawer audit-details">
                                    <summary>{t('wf_monthly_audit')}</summary>
                                    <div className="audit-details-scroll">
                                        <table className="data-table min-w-[1200px]">
                                            <thead>
                                                <tr>
                                                    <th>{t('wf_month')}</th>
                                                    <th>{t('wf_actual_position')}</th>
                                                    <th>{t('wf_target_weight_change')}</th>
                                                    <th>{t('wf_actual_weight_change')}</th>
                                                    <th>{t('wf_transmission')}</th>
                                                </tr>
                                            </thead>
                                            <tbody>
                                                {(full.data_access_audit || []).map((month) => (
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
                                    {Object.entries(walkForward.covariance_ablation.segments).map(([segment, comparison]) => (
                                        <span key={segment}>
                                            {t(`ablation_${segment}`)}:
                                            {comparison.fixed_20.status === 'ok' && comparison.ledoit_wolf.status === 'ok'
                                                ? ` 20% ${comparison.fixed_20.sharpe.toFixed(2)} / LW ${comparison.ledoit_wolf.sharpe.toFixed(2)} · DD ${(comparison.fixed_20.max_drawdown * 100).toFixed(1)}%/${(comparison.ledoit_wolf.max_drawdown * 100).toFixed(1)}%`
                                                : ` ${t('data_insufficient')}`}
                                        </span>
                                    ))}
                                </div>
                                <div className="mt-2 text-xs text-violet-200">
                                    {t('covariance_retain_fixed')}
                                </div>
                                </div>
                            </details>
                        )}
                    </div>
                )}
                {walkForward?.status === 'insufficient_data' && (
                    <div className="mt-6 p-3 rounded-lg border border-amber-500/40 bg-amber-900/10 text-amber-300 text-sm">
                        {t('wf_insufficient_data')}
                    </div>
                )}
            </div>
        </section>
    );
}
