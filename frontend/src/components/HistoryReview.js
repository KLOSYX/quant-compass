import React, { useEffect, useRef } from 'react';
import { useLanguage } from '../LanguageContext';
import ProxySearch from './ProxySearch';

// History is sampled at month-end. A mid-month cutoff excludes that month's close.
function monthIndex(date) {
    if (!date) return NaN;
    const [year, month] = date.split('-').map(Number);
    return year * 12 + month - 1;
}

function previousClose(date) {
    const [year, month] = date.split('-').map(Number);
    return new Date(Date.UTC(year, month - 1, 0)).toISOString().slice(0, 10);
}

function lastClose(date) {
    if (!Number.isFinite(monthIndex(date))) return null;
    const [year, month] = date.split('-').map(Number);
    const close = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
    return date < close ? previousClose(date) : close;
}

const proxyName = row => [row.proxy_name !== row.proxy_code && row.proxy_name, row.proxy_code].filter(Boolean).join(' ');

function usedInWindow(proxy, first) {
    return proxy?.status === 'applied' && (!first || !proxy.fund_real_start_date || proxy.fund_real_start_date > first);
}

function FundGap({ row, proxy, name, first, startDate }) {
    const { t } = useLanguage();
    const applied = proxy?.status === 'applied';
    const real = row.earliest_daily_date || proxy?.fund_real_start_date;
    const effective = applied ? proxy.proxy_start_date : real;
    const used = usedInWindow(proxy, first);
    const added = monthIndex(real) - monthIndex(effective);
    const missing = monthIndex(effective) - monthIndex(startDate);
    const setsStart = missing > 0 && monthIndex(effective) === monthIndex(first);
    return <li>
        <strong>{name}</strong>
        {setsStart && <> · <strong>{t('review_sets_start')}</strong></>}
        {missing > 0 && <> · <span className="inline-flex">{t('review_still_missing').replace('{n}', missing)}</span></>}
        <div className="panel-copy">
            {real && <span className="inline-flex">{t('history_real_start')} {real}</span>}
            {applied && added >= 0 && <> · <span className="inline-flex">
                {t('review_proxy_since').replace('{date}', effective).replace('{n}', added)}
            </span></>}
            {applied ? <div>
                <span>{t(used ? 'review_used' : 'history_proxy')}</span> · {proxyName(proxy)}
            </div> : <> · <span className="inline-flex">{t('review_no_proxy')}</span></>}
        </div>
    </li>;
}

export default function HistoryReview({ check, startDate, endDate, fundNames, substitutes, onContinue, onApply, onSearchChange }) {
    const { t } = useLanguage();
    const heading = useRef(null);
    useEffect(() => { heading.current?.focus(); }, [check]);
    const history = check.historyWindow || {};
    const {
        actual_start_date: first, actual_end_date: last, common_months: months,
        limiting_funds: limited = [], proxy_splices: proxies = [], short_sample_level: level
    } = history;
    const known = first && last && Number.isFinite(months) && months > 0;
    const shortened = history.is_truncated || limited.length > 0;
    const cutoff = lastClose(endDate);
    const requested = monthIndex(cutoff) - monthIndex(startDate) + 1;
    const missing = requested - months;
    const endsEarly = known && cutoff && last < cutoff;
    const startGap = known && monthIndex(first) > monthIndex(startDate);
    const name = code => fundNames?.[code] && fundNames[code] !== code ? `${fundNames[code]} (${code})` : code;
    const excluded = Object.keys(substitutes || {}).filter(code => substitutes[code]);
    const used = proxies.filter(row => usedInWindow(row, first));
    const otherUsed = used.filter(proxy => !limited.some(row => row.code === proxy.fund_code));
    const unused = proxies.filter(row => !usedInWindow(row, first));
    const status = !known ? 'review_unknown' : shortened ? 'review_limited'
        : used.length ? 'review_covered' : 'review_complete';
    return (
        <section className="history-window" aria-labelledby="history-review-heading">
            <h4 id="history-review-heading" tabIndex={-1} ref={heading}>{t('review_title')}</h4>
            <dl className="history-facts">
                <div><dt>{t('review_requested')}</dt><dd>{startDate} – {endDate}
                    {requested > 0 && <> · {t('review_months').replace('{n}', requested)}</>}
                </dd></div>
                {known && <div><dt>{t('review_actual')}</dt><dd>{first} – {last} · {t('review_months').replace('{n}', months)}</dd></div>}
            </dl>
            <p>
                <strong>{known && missing > 0 ? t('review_gap').replace('{n}', missing) : t(status)}</strong>
                {startGap && <> · {t('review_start_gap').replace('{start}', startDate.slice(0, 7))
                    .replace('{end}', previousClose(first).slice(0, 7))}</>}
                {['warning', 'critical', 'caution'].includes(level) && <> · {t('history_' + level)}</>}
            </p>
            {known && cutoff && cutoff !== endDate && <p className="panel-copy">
                {t('review_partial_end').replace('{date}', endDate).replace('{last}', cutoff)}
            </p>}
            {endsEarly && <p>{t('review_end_short')} {last} → {cutoff}</p>}
            {check.error && <p>{check.error}</p>}
            {limited.length > 0 && <>
                <h5>{t('history_limiting')}</h5>
                <ul className="history-choices">{limited.map(row => (
                    <FundGap key={row.code} row={row} name={name(row.code)} first={first} startDate={startDate}
                        proxy={proxies.find(proxy => proxy.fund_code === row.code) || row.active_proxy} />
                ))}</ul>
                {limited.length > 1 && <p className="panel-copy">{t('review_overlap_note')}</p>}
                {startGap && onApply && <ProxySearch history={history} startDate={startDate}
                    endDate={endDate} name={name} onApply={onApply} check={check} onSearchChange={onSearchChange} />}
            </>}
            {known && !used.length && !history.has_proxied_history && <p>{t('review_none')}</p>}
            {[[otherUsed, 'review_used'], [unused, 'review_unused']].map(([rows, title]) => rows.length > 0 && <div key={title}>
                <h5>{t(title)}</h5>
                <ul>{rows.map(row => <li key={row.fund_code}>
                    {name(row.fund_code)} ← {proxyName(row)}
                    {title === 'review_unused' && ' · ' + t(row.status === 'applied' ? 'review_not_needed'
                        : row.status === 'rejected_quality' ? 'review_rejected' : 'review_unavailable')}
                </li>)}</ul>
            </div>)}
            {excluded.length > 0 && <p>{t('review_excluded')} · {excluded.map(name).join(', ')}</p>}
            <p className="panel-copy">{t('review_scope')}</p>
            {!check.funds.length && onContinue !== null && <button className="btn btn-primary" type="button" data-testid="confirm-history" onClick={onContinue}>
                {t('review_confirm')}
            </button>}
        </section>
    );
}
