import React, { useEffect, useRef, useState } from 'react';
import { useLanguage } from '../LanguageContext';
import { formatPercentValue, formatRatio } from '../portfolioViewUtils';

const month = value => Number(value.slice(0, 4)) * 12 + Number(value.slice(5, 7));

function targetsFor(history, startDate) {
    return history.limiting_funds.map(row => {
        const proxy = history.proxy_splices?.find(item => item.fund_code === row.code) || row.active_proxy;
        const effective = proxy?.status === 'applied' ? proxy.proxy_start_date : row.earliest_daily_date;
        return { code: row.code, effective, current: proxy?.proxy_code };
    }).filter(row => row.effective && month(row.effective) > month(startDate))
        .sort((a, b) => month(b.effective) - month(a.effective));
}

export default function ProxySearch({ history, startDate, endDate, name, onApply, check, onSearchChange }) {
    const { t } = useLanguage();
    const pending = useRef(null);
    const [current, setCurrent] = useState('');
    const [reports, setReports] = useState({});
    const [chosen, setChosen] = useState({});
    useEffect(() => {
        setCurrent('');
        setReports({});
        setChosen({});
        return () => pending.current?.abort();
    }, [history, startDate, endDate]);

    const hasIntent = Boolean(current) || Object.values(chosen).some(Boolean);
    useEffect(() => {
        onSearchChange?.(hasIntent ? check : null);
        return () => onSearchChange?.(null);
    }, [hasIntent, check, onSearchChange]);
    const targets = targetsFor(history, startDate);
    if (!targets.length) return null;
    const search = async () => {
        pending.current?.abort();
        const controller = new AbortController();
        pending.current = controller;
        setReports({});
        setChosen({});
        for (const { code, effective } of targets) {
            setCurrent(code);
            let result;
            try {
                const response = await fetch('/api/history_proxy_search', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    signal: controller.signal,
                    body: JSON.stringify({ code, effective_start: effective, start_date: startDate, end_date: endDate })
                });
                if (!response.ok) throw new Error();
                result = await response.json();
            } catch {
                result = { failed: true };
            }
            if (controller.signal.aborted) return;
            setReports(previous => ({ ...previous, [code]: result }));
        }
        setCurrent('');
    };
    const entries = targets.filter(row => chosen[row.code]).map(({ code }) => ({
        fundCode: code, proxyCode: chosen[code].proxy_code, source: chosen[code].source
    }));
    const latest = Math.max(month(startDate), ...targets.map(({ code, effective }) =>
        month(chosen[code]?.proxy_start_date || effective)));
    const gain = Math.max(0, month(history.actual_start_date) - latest);
    return <div className="proxy-search">
        <div className="inline-actions">
            <button type="button" className="btn btn-secondary" onClick={search}
                disabled={Boolean(current)} aria-busy={Boolean(current)}>
                {current ? t('proxy_searching') : t('proxy_search')}
            </button>
            {current && <button type="button" className="text-link-btn" onClick={() => {
                pending.current?.abort();
                setCurrent('');
            }}>{t('proxy_stop')}</button>}
        </div>
        <div role="status" className="panel-copy">
            {current ? name(current) + ' · ' + (Object.keys(reports).length + 1) + ' / ' + targets.length : t('proxy_notice')}
        </div>
        {targets.map(({ code, current: existing }) => {
            const result = reports[code];
            if (!result) return null;
            return <div key={code} className="proxy-search-result">
                <strong>{name(code)}</strong>
                {existing && <span> · {t('proxy_replaces')} {existing}</span>}
                {result.failed ? <p>{t('history_search_failed')}</p> : <>
                    <p className="panel-copy">{t('proxy_counts').replace('{n}', result.screened).replace('{m}', result.checked)}
                        {result.unavailable?.length > 0 && <> · {t('proxy_partial')} {result.unavailable.map(key => t('proxy_missing_' + key)).join(' / ')}</>}
                    </p>
                    {!result.candidates.length && <p>{t('proxy_empty')}</p>}
                    {result.rejected?.length > 0 && <ul className="panel-copy">
                        {result.rejected.map(row => <li key={row.code}>{row.code} · {t('proxy_reject_' + row.reason)}</li>)}
                    </ul>}
                    {result.candidates.map(item => <label key={item.proxy_code} className="proxy-batch-check">
                        <input type="checkbox" checked={chosen[code] === item}
                            onChange={() => setChosen(prev => ({ ...prev, [code]: prev[code] === item ? null : item }))} />
                        <span>
                            <strong>{item.proxy_name} ({item.proxy_code})</strong>
                            <span className="panel-copy"> · {t('history_' + item.source)} · {t('proxy_' + item.reason)}</span>
                            <span className="proxy-search-metrics">{item.proxy_start_date} · +{item.extension_months} {t('proxy_months')}
                                {' · '}{t('history_overlap')} {item.overlap_months}
                                {' · '}{t('history_correlation')} {formatRatio(item.correlation, 3)}
                                {' · '}{t('history_tracking')} {formatPercentValue(item.tracking_error)}
                            </span>
                            {item.benchmark && <span className="panel-copy">{t('proxy_benchmark_label')} {item.benchmark}</span>}
                        </span>
                    </label>)}
                </>}
            </div>;
        })}
        {entries.length > 0 && <>
            <p role="status">{t('proxy_gain').replace('{n}', gain)}</p>
            <button type="button" className="btn btn-primary" disabled={Boolean(current)}
                onClick={() => onApply(entries)}>{t('proxy_confirm').replace('{n}', entries.length)}</button>
        </>}
    </div>;
}
