import React, { useEffect, useRef, useState } from 'react';
import { useLanguage } from '../LanguageContext';
import { formatPercentValue, formatRatio } from '../portfolioViewUtils';

const sources = ['auto', 'etf_nav', 'offline_etf_price'];
const sourceLabel = (source, t) => sources.includes(source) || source === 'fund_nav' ? t(`history_${source}`) : '—';
const knownReasons = new Set(['overlap_quality_failed', 'overlap_quality_passed']);
const reasonText = (reason, t) => knownReasons.has(reason) ? t(`history_reason_${reason}`) : reason;

function Facts({ rows }) {
    return <dl className="history-facts">{rows.map(([label, value]) =>
        <div key={label}><dt>{label}</dt><dd>{value ?? '—'}</dd></div>
    )}</dl>;
}

function CatalogSearch({ catalog, onBind, t }) {
    const [query, setQuery] = useState('');
    const [result, setResult] = useState(null);
    const [status, setStatus] = useState('');
    const pending = useRef(null);
    useEffect(() => () => pending.current?.abort(), []);

    const search = async event => {
        event.preventDefault();
        pending.current?.abort();
        const controller = new AbortController();
        pending.current = controller;
        setResult(null);
        setStatus('history_searching');
        try {
            const res = await fetch(`/api/offline_etfs?q=${encodeURIComponent(query.trim())}`, { signal: controller.signal });
            if (!res.ok) throw new Error();
            const data = await res.json();
            if (controller.signal.aborted) return;
            setResult(data);
            setStatus(data.catalog?.available && !data.items?.length ? 'history_no_matches' : '');
        } catch {
            if (!controller.signal.aborted) setStatus('history_search_failed');
        }
    };
    const coverage = result?.catalog ?? catalog;
    return <>
        <form className="history-actions" onSubmit={search}>
            <input type="search" aria-label={t('history_query')} placeholder={t('history_query')} value={query}
                onChange={event => {
                    pending.current?.abort();
                    setQuery(event.target.value);
                    setResult(null);
                    setStatus('');
                }} />
            <button className="btn btn-secondary" type="submit" disabled={status === 'history_searching'}
                aria-busy={status === 'history_searching'}>{t('history_search')}</button>
        </form>
        {coverage && <p className="panel-copy">{coverage.available
            ? `${t('history_catalog')} · ${coverage.codes ?? '—'} ETF · ${coverage.first_price_date ?? '—'} – ${coverage.latest_price_date ?? '—'}`
            : t('history_catalog_unavailable')}</p>}
        <div role="status">{status && t(status)}</div>
        {!!result?.items?.length && <ul>{result.items.map(item =>
            <li key={item.etf_code}><button type="button" className="text-link-btn" onClick={() => onBind(item.etf_code)}>
                {item.name} · {item.etf_code} · {item.first_price_date ?? '—'} – {item.latest_price_date ?? '—'}
            </button></li>
        )}</ul>}
    </>;
}

function LimitingFund({ fund, historyWindow, fundCodes, fundNames, substitutes, onBindHistoryProxy, onSubstituteChange, t }) {
    const [primary, setPrimary] = useState('');
    const limiting = historyWindow.limiting_funds || [];
    const realStarts = historyWindow.fund_real_starts || {};
    // Use each candidate's own inception date from fund_real_starts so simultaneous new funds
    // do not mask older eligible primaries.
    const older = fundCodes.filter(code => {
        if (code === fund.code || code === 'RiskFree' || substitutes[code]) return false;
        const splice = historyWindow.proxy_splices?.find(row => row.fund_code === code && row.status === 'applied');
        const first = realStarts[code]
            ?? (splice ? splice.fund_real_start_date
                : limiting.find(row => row.code === code)?.earliest_daily_date ?? fund.recovered_start_date_if_resolved);
        return first && first < fund.earliest_daily_date;
    });
    const canLinkSubstitute = !substitutes[fund.code] && !Object.values(substitutes).includes(fund.code) && older.length > 0;
    const bind = (code, source = 'auto') => onBindHistoryProxy(fund.code, code, source);
    return <article className="history-item">
        <h6>{fund.name || fundNames[fund.code]} · {fund.code}</h6>
        <Facts rows={[
            [t('history_real_start'), fund.earliest_daily_date],
            [t('history_recovered'), fund.recovered_start_date_if_resolved],
            [t('history_recovered_months'), fund.recovered_months_if_resolved]
        ]} />
        <ol className="history-choices">
            <li><strong>{t('history_bind')}</strong>
                <div className="history-actions">{(fund.suggested_proxies || []).map(item => {
                    const code = item.proxy_code || item.etf_code;
                    const source = item.source || item.recommended_source || 'auto';
                    return <button key={`${code}-${source}`} type="button" className="btn btn-secondary" onClick={() => bind(code, source)}>
                        {item.proxy_name || item.name} · {code} · {sourceLabel(source, t)}
                        {item.estimated_extension_months != null && ` · ${t('history_extension').replace('{months}', '+' + item.estimated_extension_months)}`}
                    </button>;
                })}</div>
                <CatalogSearch catalog={historyWindow.offline_etf_catalog} onBind={bind} t={t} />
            </li>
            <li><strong>{t('history_substitute')}</strong>
                {canLinkSubstitute ? <>
                    <p>{t('history_same_exposure')}</p>
                    <div className="history-actions">
                        <select aria-label={t('history_primary')} value={primary} onChange={event => setPrimary(event.target.value)}>
                            <option value="">{t('history_primary')}</option>
                            {older.map(code => <option key={code} value={code}>{fundNames[code]} · {code}</option>)}
                        </select>
                        <button type="button" className="btn btn-secondary" disabled={!older.includes(primary)}
                            onClick={() => onSubstituteChange(fund.code, primary)}>{t('history_link')}</button>
                    </div>
                </> : <p>{t('history_no_primary')}</p>}
            </li>
            <li><strong>{t('history_keep')}</strong><p>{t('history_keep_note')}</p></li>
        </ol>
    </article>;
}

function ProxyRecord({ row, onBindHistoryProxy, onRemoveHistoryProxy, t }) {
    const applied = row.status === 'applied';
    const source = row.requested_source || 'auto';
    const alternative = row.recommended_alternative_source;
    const change = next => onBindHistoryProxy(row.fund_code, row.proxy_code, next);
    return <article className={`history-item history-record history-${row.status}`}>
        <h6>{t(`history_${row.status}`)} · {row.fund_code} ← {row.proxy_name} {row.proxy_code}</h6>
        <span className="history-badge">{sourceLabel(row.selected_source || source, t)}</span>
        <Facts rows={[
            ...(applied ? [[t('history_proxy_start'), row.proxy_start_date], [t('history_real_start'), row.fund_real_start_date]] : []),
            [t('history_overlap'), row.overlap_months],
            [t('history_correlation'), formatRatio(row.monthly_correlation, 3)],
            [t('history_tracking'), formatPercentValue(row.monthly_tracking_error)]
        ]} />
        {!applied && <p>{t('history_no_splice')} {reasonText(row.reason, t)}</p>}
        <div className="history-actions">
            {applied && source !== 'fund_nav' && <label>{t('history_source')} <select value={source} onChange={event => change(event.target.value)}>
                {sources.map(value => <option key={value} value={value}>{sourceLabel(value, t)}</option>)}
            </select></label>}
            {!applied && sources.includes(alternative) && <button type="button" className="btn btn-secondary" onClick={() => change(alternative)}>
                {t('history_switch')} {sourceLabel(alternative, t)}
            </button>}
            <button type="button" className="text-link-btn" onClick={() => onRemoveHistoryProxy(row.fund_code)}>{t('history_remove')}</button>
        </div>
    </article>;
}

export default function HistoryWindowBanner({ historyWindow, fundCodes = [], fundNames = {}, substitutes = {},
    onBindHistoryProxy, onRemoveHistoryProxy, onSubstituteChange }) {
    const { t } = useLanguage();
    const splices = historyWindow?.proxy_splices || [];
    const replayTruncated = Boolean(historyWindow?.replay_truncated);
    const months = historyWindow?.common_months;
    const replayMonths = replayTruncated ? historyWindow.replay_months : months;
    const effectiveMonths = Number.isFinite(months) && Number.isFinite(replayMonths)
        ? Math.min(months, replayMonths) : (replayMonths ?? months);
    if (!historyWindow?.needs_attention && !historyWindow?.has_proxied_history
        && !replayTruncated && !splices.some(row => row.status !== 'applied')) return null;
    const severity = historyWindow.short_sample_level || (effectiveMonths < 24 ? 'critical'
        : effectiveMonths < 36 || historyWindow.is_truncated || replayTruncated ? 'warning'
            : effectiveMonths < 60 ? 'caution' : 'adequate');
    const seenLimiting = new Set((historyWindow.limiting_funds || []).map(row => row.code));
    const limitingRows = [
        ...(historyWindow.limiting_funds || []),
        ...(historyWindow.replay_limiting_funds || []).filter(row => !seenLimiting.has(row.code))
    ];
    return <section aria-label={t('history_title')} className={`history-window history-${severity}`}>
        <h4>{t('history_title')} · {t(`history_${severity}`)}</h4>
        <Facts rows={[
            [t('history_requested'), historyWindow.requested_start_date],
            [t('history_actual'), historyWindow.actual_start_date],
            [t('history_common'), months],
            ...(replayTruncated ? [
                [t('history_replay_start'), historyWindow.replay_start_date],
                [t('history_replay_months'), historyWindow.replay_months]
            ] : [])
        ]} />
        {replayTruncated && <p>{t('history_replay_truncated_note')}</p>}
        {Number.isFinite(effectiveMonths) && effectiveMonths < 36 && <p>{t('history_cycle')}</p>}
        {!!limitingRows.length && <>
            <h5>{t('history_limiting')}</h5>
            {limitingRows.map(fund => <LimitingFund key={fund.code} {...{ fund, historyWindow, fundCodes,
                fundNames, substitutes, onBindHistoryProxy, onSubstituteChange, t }} />)}
        </>}
        {!!splices.length && <>
            <h5>{t('history_provenance')}</h5>
            {splices.map(row => <ProxyRecord key={row.fund_code} {...{ row, onBindHistoryProxy, onRemoveHistoryProxy, t }} />)}
        </>}
    </section>;
}
