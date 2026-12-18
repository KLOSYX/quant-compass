import React, { useState } from 'react';
import { AlertTriangle, CheckCircle2, Search, Sparkles } from 'lucide-react';
import { useLanguage } from '../LanguageContext';

const money = value => Number.isFinite(value) ? `¥${Number(value).toFixed(2)}` : '—';

function CandidatePicker({ item, onPickCode, t }) {
    const [query, setQuery] = useState('');
    const [results, setResults] = useState(null);
    const [searchError, setSearchError] = useState(false);
    const [searching, setSearching] = useState(false);

    const runSearch = async () => {
        const trimmed = query.trim();
        if (searching || !trimmed) return;
        setSearching(true);
        setSearchError(false);
        try {
            const resp = await fetch(`/api/holdings/search_funds?q=${encodeURIComponent(trimmed)}&limit=8`);
            if (!resp.ok) throw new Error();
            const data = await resp.json();
            setResults(Array.isArray(data.items) ? data.items : []);
        } catch {
            setSearchError(true);
            setResults([]);
        } finally {
            setSearching(false);
        }
    };

    return (
        <div className="import-candidate-box">
            {item.candidates?.length > 0 && (
                <select
                    aria-label={`${t('import_select_candidate')} ${item.raw_name}`}
                    className="form-input import-candidate-select"
                    value={item.selectedCode || ''}
                    onChange={event => {
                        const code = event.target.value;
                        const found = item.candidates.find(c => c.code === code);
                        if (found) onPickCode(found);
                    }}
                >
                    <option value="">{t('import_select_candidate')}</option>
                    {item.candidates.map(cand => (
                        <option key={cand.code} value={cand.code}>
                            {cand.code} · {cand.name}{cand.in_workbench ? ` (${t('import_in_pool_badge')})` : ''}
                        </option>
                    ))}
                </select>
            )}
            <div className="import-search-row">
                <input
                    type="text"
                    className="form-input"
                    value={query}
                    onChange={e => setQuery(e.target.value)}
                    onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void runSearch(); } }}
                    placeholder={t('import_search_placeholder')}
                    aria-label={`${t('import_search_placeholder')} ${item.raw_name}`}
                />
                <button type="button" className="btn btn-secondary" aria-busy={searching} disabled={searching || !query.trim()} onClick={runSearch}>
                    <Search size={14} aria-hidden="true" />
                    <span>{t('import_search_btn')}</span>
                </button>
            </div>
            {results !== null && (
                <div className="import-search-results">
                    {searchError ? (
                        <span className="field-help">{t('import_parse_error')}</span>
                    ) : results.length === 0 ? (
                        <span className="field-help">{t('import_search_empty')}</span>
                    ) : results.map(hit => (
                        <button
                            key={hit.code}
                            type="button"
                            className="import-search-hit"
                            onClick={() => { onPickCode(hit); setResults(null); setQuery(''); }}
                        >
                            <strong>{hit.code}</strong>
                            <span>{hit.name}</span>
                        </button>
                    ))}
                </div>
            )}
        </div>
    );
}

export default function HoldingsImportReviewList({
    items,
    onToggleItem,
    onChangeBucket,
    onPickCandidate,
    onToggleAddToPool,
    onToggleSourceRow,
    fundCodes
}) {
    const { t } = useLanguage();
    const [editingGroupId, setEditingGroupId] = useState(null);

    return (
        <div className="import-review-list">
            {items.map(item => {
                const isFund = item.bucket === 'fund';
                const unresolved = Boolean(item.effectiveIncluded) && isFund && !item.selectedCode;
                const inPool = Boolean(item.selectedCode && fundCodes.includes(item.selectedCode));
                const showPicker = isFund && (!item.selectedCode || editingGroupId === item.group_id);
                const warningKey = item.warning ? `import_warn_${item.warning}` : null;
                const activeRows = item.source_rows.filter(r => r.roleAllowed);

                return (
                    <article
                        key={item.group_id}
                        className={`import-review-card${unresolved ? ' is-review' : ''}${!item.effectiveIncluded ? ' is-excluded' : ''}`}
                    >
                        <div className="import-card-top">
                            <label className="import-check-wrap">
                                <input
                                    type="checkbox"
                                    checked={item.included}
                                    onChange={() => onToggleItem(item.group_id)}
                                />
                                <div className="import-card-titles">
                                    <strong>{item.selectedName || item.matched_name || item.raw_name}</strong>
                                    <div className="import-card-badges">
                                        {item.selectedCode && isFund && (
                                            <span className="asset-code">{item.selectedCode}</span>
                                        )}
                                        {isFund && item.selectedCode && (
                                            <span className={`ledger-pill${inPool ? ' ledger-pill-success' : ' ledger-pill-accent'}`}>
                                                {t(inPool ? 'import_in_pool_badge' : 'import_new_fund_badge')}
                                            </span>
                                        )}
                                        {unresolved && (
                                            <span className="ledger-pill ledger-pill-warning">
                                                <AlertTriangle size={12} aria-hidden="true" />
                                                {t('import_kpi_needs_review')}
                                            </span>
                                        )}
                                    </div>
                                </div>
                            </label>

                            <div className="import-card-right">
                                <select
                                    aria-label={`${item.raw_name} bucket`}
                                    className="form-input import-bucket-select"
                                    value={item.bucket}
                                    onChange={e => onChangeBucket(item.group_id, e.target.value)}
                                >
                                    <option value="fund">{t('import_bucket_fund')}</option>
                                    <option value="risk_free">{t('import_bucket_risk_free')}</option>
                                    <option value="cash">{t('import_bucket_cash')}</option>
                                    <option value="exclude">{t('import_bucket_exclude')}</option>
                                </select>
                                <div className="import-card-amount">
                                    <strong>{money(item.computedAmount)}</strong>
                                    {item.previous_amount != null && (
                                        <small>
                                            {t('import_prev_amount')
                                                .replace('{prev}', money(item.previous_amount))
                                                .replace('{next}', money(item.computedAmount))}
                                        </small>
                                    )}
                                </div>
                            </div>
                        </div>

                        {unresolved && warningKey && (
                            <p className="import-warn-line">
                                <AlertTriangle size={13} aria-hidden="true" />
                                <span>{t(warningKey)}</span>
                            </p>
                        )}

                        {item.ai_suggestion && (
                            <p className="import-ai-hint">
                                <Sparkles size={13} aria-hidden="true" />
                                <span>
                                    {t('import_ai_hint_prefix').replace('{confidence}', item.ai_suggestion.confidence)}
                                    {item.ai_suggestion.reason}
                                </span>
                                {item.ai_suggestion.suggested_code && !item.selectedCode && (
                                    <button
                                        type="button"
                                        className="text-link-btn"
                                        onClick={() => {
                                            const cand = item.candidates.find(c => c.code === item.ai_suggestion.suggested_code);
                                            if (cand) onPickCandidate(item.group_id, cand);
                                        }}
                                    >
                                        <CheckCircle2 size={13} aria-hidden="true" />
                                        {item.ai_suggestion.suggested_code}
                                    </button>
                                )}
                            </p>
                        )}

                        {isFund && item.selectedCode && !showPicker && (
                            <div className="import-fund-actions">
                                {!inPool && item.included && (
                                    <label className="import-inline-check">
                                        <input
                                            type="checkbox"
                                            checked={Boolean(item.addToPool)}
                                            onChange={() => onToggleAddToPool(item.group_id)}
                                        />
                                        <span>{t('import_add_to_pool_label')}</span>
                                    </label>
                                )}
                                <button
                                    type="button"
                                    className="text-link-btn"
                                    onClick={() => setEditingGroupId(item.group_id)}
                                >
                                    {t('import_change_code_btn')}
                                </button>
                            </div>
                        )}

                        {showPicker && (
                            <CandidatePicker
                                item={item}
                                t={t}
                                onPickCode={cand => {
                                    onPickCandidate(item.group_id, cand);
                                    setEditingGroupId(null);
                                }}
                            />
                        )}

                        {activeRows.length > 0 && (
                            <details className="import-sources-details">
                                <summary>{t('import_sources_toggle').replace('{count}', activeRows.length)}</summary>
                                <ul className="import-sources-list">
                                    {activeRows.map(row => (
                                        <li key={row.row_id}>
                                            <label>
                                                <input
                                                    type="checkbox"
                                                    checked={row.included}
                                                    onChange={() => onToggleSourceRow(item.group_id, row.row_id)}
                                                />
                                                <span className="import-source-name">{row.raw_name}</span>
                                                {row.channel && <span className="ledger-pill">{row.channel}</span>}
                                                {row.role && <span className="ledger-pill">{row.role}</span>}
                                            </label>
                                            <span className="tabular-amount">{money(row.amount)}</span>
                                        </li>
                                    ))}
                                </ul>
                            </details>
                        )}
                    </article>
                );
            })}
        </div>
    );
}
