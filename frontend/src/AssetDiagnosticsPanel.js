import React from 'react';
import { Activity } from 'lucide-react';
import { useLanguage } from './LanguageContext';
import { formatPercentValue } from './portfolioViewUtils';

const HEADERS = [
    'header_fund', 'diag_col_total_return', 'diag_col_cagr', 'diag_col_optimizer_return',
    'diag_col_volatility', 'diag_col_frontier_use', 'diag_col_max_weight', 'diag_col_diagnosis'
];

function diagnosisText(item, t) {
    if (item.status === 'risk_free_anchor') return t('diag_reason_risk_free_anchor');
    if (item.status === 'selected_on_frontier') {
        return `${t('diag_reason_selected_on_frontier')} (${item.frontier_points_used}/${item.frontier_point_count})`;
    }
    return t(item.status === 'below_risk_free' ? 'diag_reason_below_risk_free' : 'diag_reason_unused_in_sample');
}

export default function AssetDiagnosticsPanel({ diagnostics }) {
    const { t } = useLanguage();
    if (!diagnostics?.length) return null;
    return (
        <div className="dashboard-card audit-panel">
            <div className="card-header">
                <h3 className="card-title"><Activity size={20} className="card-icon" />{t('asset_diagnostics_title')}</h3>
            </div>
            <p className="panel-copy">{t('asset_diagnostics_note')}</p>
            <div className="table-scroll-wrap">
                <table className="data-table">
                    <thead><tr>{HEADERS.map(key => <th key={key}>{t(key)}</th>)}</tr></thead>
                    <tbody>
                        {diagnostics.map(item => (
                            <tr key={`diag-${item.code}`}>
                                <td>{item.name} <span className="asset-code">({item.code})</span></td>
                                <td className="font-mono">{formatPercentValue(item.sample_total_return)}</td>
                                <td className="font-mono">{formatPercentValue(item.sample_cagr)}</td>
                                <td className="font-mono metric-success">{formatPercentValue(item.optimizer_expected_return)}</td>
                                <td className="font-mono">{formatPercentValue(item.annualized_volatility)}</td>
                                <td className="font-mono">{item.frontier_points_used}/{item.frontier_point_count}</td>
                                <td className="font-mono">{formatPercentValue(item.max_frontier_weight)}</td>
                                <td className={item.frontier_points_used === 0 && item.code !== 'RiskFree' ? 'metric-warning' : 'diagnostic-copy'}>
                                    {diagnosisText(item, t)}
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    );
}
