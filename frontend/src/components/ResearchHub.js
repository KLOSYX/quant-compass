import React from 'react';
import { ArrowLeft, BarChart3, Play, Sparkles } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import BacktestSection from './BacktestSection';
import AssetDiagnosticsPanel from '../AssetDiagnosticsPanel';

export default function ResearchHub({
    hasTarget,
    hasAssets,
    analysisResult,
    strategyResult,
    planInputs,
    fundNames,
    historyActions,
    loading,
    error,
    onRunBacktest,
    onRunAnalysis,
    onBackHome,
    onOpenGoal
}) {
    const { t } = useLanguage();
    const hasCurrentBacktest = Boolean(strategyResult && strategyResult.inputs === planInputs);

    return (
        <section className="wizard-shell research-shell" aria-labelledby="research-hub-heading">
            <div className="wizard-top-bar">
                <button type="button" className="text-link-btn" onClick={onBackHome}>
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
                    <button type="button" className="btn btn-primary" onClick={() => onOpenGoal(1)}>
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
                            disabled={loading.strategy} aria-busy={loading.strategy}
                            onClick={onRunBacktest}
                        >
                            <Play size={15} aria-hidden="true" />
                            {loading.strategy
                                ? t('analyzing')
                                : hasCurrentBacktest
                                    ? t('research_rerun_backtest_cta')
                                    : t('research_run_backtest_cta')}
                        </button>
                        {!analysisResult && hasAssets && (
                            <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={loading.analysis} aria-busy={loading.analysis}
                                onClick={onRunAnalysis}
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

            {loading.strategy && (
                <div className="loading-panel" role="progressbar" aria-label={t('workbench_loading_backtest')}>
                    <span>{t('workbench_loading_backtest')}</span>
                    <div aria-hidden="true"><i /><i /><i /></div>
                </div>
            )}

            {hasCurrentBacktest && (
                <BacktestSection
                    strategyResult={strategyResult}
                    fundNames={fundNames}
                    historyActions={historyActions}
                />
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
                                    ['fixed_20', 'ledoit_wolf'].map(method => {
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
        </section>
    );
}
