import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowRight } from 'lucide-react';
import { useLanguage } from '../LanguageContext';

export function getActionableProxyFunds(historyWindow) {
    if (!historyWindow?.needs_attention) return [];
    return (historyWindow.limiting_funds || []).filter(
        fund => !fund.active_proxy && Array.isArray(fund.suggested_proxies) && fund.suggested_proxies.length > 0
    );
}

const proxyCodeOf = item => item?.proxy_code || item?.etf_code || '';
const proxySourceOf = item => item?.source || item?.recommended_source || 'auto';
const proxyNameOf = item => item?.proxy_name || item?.name || proxyCodeOf(item);

function buildInitialSelection(funds) {
    const selected = {};
    const choices = {};
    funds.forEach(fund => {
        selected[fund.code] = true;
        const first = fund.suggested_proxies?.[0];
        if (first) choices[fund.code] = `${proxyCodeOf(first)}|${proxySourceOf(first)}`;
    });
    return { selected, choices };
}

export default function HistoryProxyBatchCard({
    funds,
    fundNames = {},
    mode = 'precheck',
    busy = false,
    onApplyBatch,
    onSkip
}) {
    const { t } = useLanguage();
    const fundKey = funds.map(f => f.code).join(',');
    const prevKeyRef = useRef(fundKey);
    const [selectedMap, setSelectedMap] = useState(() => buildInitialSelection(funds).selected);
    const [choiceMap, setChoiceMap] = useState(() => buildInitialSelection(funds).choices);

    useEffect(() => {
        if (prevKeyRef.current === fundKey) return;
        prevKeyRef.current = fundKey;
        const initial = buildInitialSelection(funds);
        setSelectedMap(initial.selected);
        setChoiceMap(initial.choices);
    }, [fundKey, funds]);

    if (!funds.length) return null;

    const chosenEntries = funds
        .filter(fund => selectedMap[fund.code])
        .map(fund => {
            const raw = choiceMap[fund.code];
            const [proxyCode, source] = raw ? raw.split('|') : [
                proxyCodeOf(fund.suggested_proxies[0]),
                proxySourceOf(fund.suggested_proxies[0])
            ];
            return { fundCode: fund.code, proxyCode, source: source || 'auto' };
        })
        .filter(entry => entry.proxyCode);

    const handleSubmit = () => {
        if (chosenEntries.length > 0) onApplyBatch(chosenEntries);
        else onSkip?.();
    };

    const applyLabel = chosenEntries.length > 0
        ? t(mode === 'precheck' ? 'goal_proxy_batch_apply' : 'goal_proxy_batch_apply_rerun')
            .replace('{count}', chosenEntries.length)
        : t('goal_proxy_batch_skip');

    return (
        <section
            className="decision-alert proxy-quick-banner proxy-batch-card"
            aria-label={t('goal_proxy_banner_title').replace('{count}', funds.length)}
        >
            <AlertTriangle size={18} aria-hidden="true" />
            <div className="proxy-quick-body">
                <strong>{t('goal_proxy_banner_title').replace('{count}', funds.length)}</strong>
                <p>{t('goal_proxy_banner_desc')}</p>

                <ul className="proxy-batch-list">
                    {funds.map(fund => {
                        const name = fund.name || fundNames[fund.code] || fund.code;
                        const options = fund.suggested_proxies || [];
                        const checked = Boolean(selectedMap[fund.code]);
                        return (
                            <li key={fund.code} className="proxy-batch-item">
                                <label className="proxy-batch-check">
                                    <input
                                        type="checkbox"
                                        checked={checked}
                                        disabled={busy}
                                        onChange={e => setSelectedMap(prev => ({ ...prev, [fund.code]: e.target.checked }))}
                                    />
                                    <span className="proxy-batch-fund">
                                        <strong>{name}</strong>
                                        <span className="asset-code">{fund.code}</span>
                                        {fund.earliest_daily_date && (
                                            <span className="ledger-pill">
                                                {t('goal_proxy_inception_tag').replace('{date}', fund.earliest_daily_date)}
                                            </span>
                                        )}
                                    </span>
                                </label>
                                <div className="proxy-batch-target">
                                    {options.length > 1 ? (
                                        <select
                                            className="form-input"
                                            aria-label={`${name} ${t('history_proxy')}`}
                                            disabled={!checked || busy}
                                            value={choiceMap[fund.code] || ''}
                                            onChange={e => setChoiceMap(prev => ({ ...prev, [fund.code]: e.target.value }))}
                                        >
                                            {options.map(item => {
                                                const code = proxyCodeOf(item);
                                                const source = proxySourceOf(item);
                                                return (
                                                    <option key={`${code}-${source}`} value={`${code}|${source}`}>
                                                        ← {proxyNameOf(item)} ({code})
                                                    </option>
                                                );
                                            })}
                                        </select>
                                    ) : (
                                        <span className="proxy-batch-single">
                                            ← {proxyNameOf(options[0])} <span className="asset-code">({proxyCodeOf(options[0])})</span>
                                        </span>
                                    )}
                                </div>
                            </li>
                        );
                    })}
                </ul>

                <div className="inline-actions proxy-batch-actions">
                    <button
                        type="button"
                        className="btn btn-primary"
                        disabled={busy || (mode !== 'precheck' && chosenEntries.length === 0)}
                        onClick={handleSubmit}
                    >
                        {applyLabel}
                        <ArrowRight size={15} aria-hidden="true" />
                    </button>
                    {mode === 'precheck' && onSkip && (
                        <button type="button" className="btn btn-secondary" disabled={busy} onClick={onSkip}>
                            {t('goal_proxy_batch_skip')}
                        </button>
                    )}
                </div>
            </div>
        </section>
    );
}
