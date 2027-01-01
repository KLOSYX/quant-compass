import React from 'react';
import { ArrowLeft, BarChart3, Play, Sparkles } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { useWorkbench } from '../hooks/useWorkbenchState';
import { LoadingPanel } from './ui';
import BacktestSection from './BacktestSection';
import AssetDiagnosticsPanel from '../AssetDiagnosticsPanel';

const ABLATION_HEADERS = ['ablation_segment', 'ablation_method', null, 'walk_forward_max_dd', 'walk_forward_stability', 'shrinkage_intensity'];

export default function ResearchHub() {
    const { t } = useLanguage();
    const {
        hasTarget, hasAssets, analysisResult, strategyResult, planInputs, fundNames,
        historyActions, loading, error, handleRunBacktest, handleAnalysisSubmit, openHome, openGoal
    } = useWorkbench();
    const hasCurrentBacktest = Boolean(strategyResult && strategyResult.inputs === planInputs);

    return (
        <section className="wizard-shell research-shell" aria-labelledby="research-hub-heading">
            <div className="wizard-top-bar">
                <button type="button" className="text-link-btn" onClick={openHome}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    {t('nav_back_home')}
                </button>
            </div>
            <div className="wizard-header">
                <h2 id="research-hub-heading">{t('research_title')}</h2>
                <p className="panel-copy">{t('research_subtitle')}</p>
            </div>
            {error && <div role="alert" className="inline-alert inline-alert-danger">{error}</div>}

            {!hasTarget ? (
                <div className="dashboard-card research-empty-card">
                    <p>{t('research_need_target_notice')}</p>
                    <button type="button" className="btn btn-primary" onClick={() => openGoal(1)}>
                        {t('research_go_goal_cta')}
                    </button>
                </div>
            ) : (
                <div className="dashboard-card research-launch-card">
                    <div className="card-header">
                        <h3 className="card-title"><BarChart3 size={19} aria-hidden="true" />{t('backtest_title')}</h3>
                    </div>
                    <p className="panel-copy">{t('research_backtest_desc')}</p>
                    <div className="inline-actions">
                        <button
                            type="button"
                            className="btn btn-primary"
                            disabled={loading.strategy}
                            aria-busy={loading.strategy}
                            onClick={handleRunBacktest}
                        >
                            <Play size={15} aria-hidden="true" />
                            {loading.strategy
                                ? t('analyzing')
                                : t(hasCurrentBacktest ? 'research_rerun_backtest_cta' : 'research_run_backtest_cta')}
                        </button>
                        {!analysisResult && hasAssets && (
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={loading.analysis}
                                aria-busy={loading.analysis}
                                onClick={handleAnalysisSubmit}
                            >
                                <Sparkles size={15} aria-hidden="true" />
                                {loading.analysis ? t('analyzing') : t('research_load_diagnostics_cta')}
                            </button>
                        )}
                    </div>
                    {!hasCurrentBacktest && !loading.strategy && (
                        <p className="ledger-meta-note">{t('research_empty_backtest_hint')}</p>
                    )}
                </div>
            )}

            {loading.strategy && <LoadingPanel label={t('workbench_loading_backtest')} />}
            {hasCurrentBacktest && (
                <BacktestSection strategyResult={strategyResult} fundNames={fundNames} historyActions={historyActions} />
            )}
            {analysisResult?.asset_diagnostics?.length > 0 && (
                <div className="dashboard-card">
                    <AssetDiagnosticsPanel diagnostics={analysisResult.asset_diagnostics} />
                </div>
            )}
            {analysisResult?.covariance_ablation?.segments && (
                <div className="dashboard-card evidence-panel">
                    <div className="card-header">
                        <h3 className="card-title">{t('covariance_ablation_title')}</h3>
                    </div>
                    <p className="panel-copy">{t('covariance_ablation_note')}</p>
                    <div className="state-notice state-neutral">{t('covariance_retain_fixed')}</div>
                    <div className="table-scroll-wrap">
                        <table className="data-table">
                            <thead>
                                <tr>{ABLATION_HEADERS.map((key, idx) => <th key={idx}>{key ? t(key) : 'Sharpe'}</th>)}</tr>
                            </thead>
                            <tbody>
                                {Object.entries(analysisResult.covariance_ablation.segments).flatMap(([segment, comparison]) =>
                                    ['fixed_20', 'ledoit_wolf'].map(method => {
                                        const m = comparison[method];
                                        const ok = m.status === 'ok';
                                        return (
                                            <tr key={`${segment}-${method}`}>
                                                <td>{t(`ablation_${segment}`)}</td>
                                                <td>{method === 'fixed_20' ? t('fixed_shrinkage') : 'Ledoit–Wolf'}</td>
                                                <td>{ok ? m.sharpe.toFixed(2) : t('data_insufficient')}</td>
                                                <td>{ok ? `${(m.max_drawdown * 100).toFixed(1)}%` : '—'}</td>
                                                <td>{ok ? `${(m.weight_stability * 100).toFixed(1)}%` : '—'}</td>
                                                <td>{ok ? `${(m.average_shrinkage_intensity * 100).toFixed(1)}%` : '—'}</td>
                                            </tr>
                                        );
                                    })
                                )}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}
        </section>
    );
}
