import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Check, FileSpreadsheet, Sparkles, Upload, X } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { formatErrorDetail } from '../hooks/workbenchHelpers';
import { runViewTransition } from '../utils/viewTransition';
import HoldingsImportReviewList from './HoldingsImportReviewList';
import '../styles/importModal.css';

const money = value => Number.isFinite(value) ? `¥${Number(value).toFixed(2)}` : '¥0.00';

function decodeFileBytes(buffer) {
    try {
        return new TextDecoder('utf-8', { fatal: true }).decode(buffer);
    } catch {
        try {
            return new TextDecoder('gb18030').decode(buffer);
        } catch {
            return new TextDecoder('utf-8').decode(buffer);
        }
    }
}

function hydrateDraftItems(groupedItems, fundCodes) {
    return (groupedItems || []).map(item => ({
        ...item,
        included: item.bucket !== 'exclude',
        selectedCode: item.matched_code || null,
        selectedName: item.matched_name || null,
        addToPool: Boolean(item.bucket === 'fund' && item.matched_code && !fundCodes.includes(item.matched_code)),
        source_rows: (item.source_rows || []).map(row => ({ ...row, included: true }))
    }));
}

export default function HoldingsImportModal({
    open,
    onClose,
    fundCodes,
    fundNames,
    initialHoldings,
    currentCash,
    hasConfirmedTarget,
    targetHasRiskFree,
    onConfirmImport
}) {
    const { t } = useLanguage();
    const [tab, setTab] = useState('csv');
    const [rawContent, setRawContent] = useState('');
    const [fileName, setFileName] = useState('');
    const [readingFile, setReadingFile] = useState(false);
    const [useAi, setUseAi] = useState(false);
    const [provider, setProvider] = useState('gemini');
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState('');
    const [parsed, setParsed] = useState(null);
    const [items, setItems] = useState([]);
    const [selectedRoles, setSelectedRoles] = useState([]);
    const [unmatchedDecisions, setUnmatchedDecisions] = useState({});
    const [applyCash, setApplyCash] = useState(true);
    const closeRef = useRef(null);
    const requestClose = useCallback(() => {
        runViewTransition({
            scope: 'modal',
            type: 'modal-close',
            update: onClose
        });
    }, [onClose]);

    useEffect(() => {
        if (!open) {
            setTab('csv');
            setRawContent('');
            setFileName('');
            setError('');
            setParsed(null);
            setItems([]);
            setSelectedRoles([]);
            setUnmatchedDecisions({});
            setApplyCash(true);
            return undefined;
        }
        closeRef.current?.focus();
        const onKey = event => { if (event.key === 'Escape') { event.preventDefault(); requestClose(); } };
        document.addEventListener('keydown', onKey);
        return () => document.removeEventListener('keydown', onKey);
    }, [open, requestClose]);

    const workbenchFundsMap = useMemo(() => (
        Object.fromEntries(fundCodes.map(code => [code, fundNames[code] || code]))
    ), [fundCodes, fundNames]);

    const currentHoldingsNumbers = useMemo(() => (
        Object.fromEntries(
            Object.entries(initialHoldings || {})
                .map(([code, val]) => [code, parseFloat(val)])
                .filter(([, num]) => Number.isFinite(num) && num >= 0)
        )
    ), [initialHoldings]);

    const runParse = async (overrideMonth = null) => {
        if (!rawContent.trim()) {
            setError(t('import_empty_error'));
            return;
        }
        setLoading(true);
        setError('');
        try {
            const response = await fetch('/api/holdings/parse_import', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    input_mode: tab,
                    content: rawContent,
                    selected_month: overrideMonth,
                    workbench_funds: workbenchFundsMap,
                    current_holdings: currentHoldingsNumbers,
                    current_cash: Math.max(0, parseFloat(currentCash) || 0),
                    target_has_risk_free: Boolean(targetHasRiskFree),
                    use_ai: useAi,
                    provider,
                    cloud_consent: useAi
                })
            });
            const data = await response.json().catch(() => null);
            if (!response.ok) {
                throw new Error(formatErrorDetail(data?.detail, response.status) || t('import_parse_error'));
            }
            setParsed(data);
            setItems(hydrateDraftItems(data.grouped_items, fundCodes));
            setSelectedRoles(data.available_roles || []);
            setUnmatchedDecisions(
                Object.fromEntries((data.unmatched_existing_holdings || []).map(item => [item.code, 'keep']))
            );
            setApplyCash(true);
        } catch (err) {
            setError(err.message || t('import_parse_error'));
        } finally {
            setLoading(false);
        }
    };

    const handleFileChange = async event => {
        const file = event.target.files?.[0];
        if (!file) return;
        setFileName(file.name);
        setError('');
        setReadingFile(true);
        setRawContent('');
        try {
            setRawContent(decodeFileBytes(await file.arrayBuffer()));
        } catch {
            setError(t('import_parse_error'));
        } finally {
            setReadingFile(false);
        }
    };

    const roleSet = useMemo(() => new Set(selectedRoles), [selectedRoles]);

    const computedItems = useMemo(() => (
        items.map(item => {
            const rowsWithRole = item.source_rows.map(row => ({
                ...row,
                roleAllowed: !row.role || roleSet.size === 0 || roleSet.has(row.role)
            }));
            const activeSourceRows = rowsWithRole.filter(row => row.roleAllowed && row.included);
            const hasActiveRows = activeSourceRows.length > 0;
            const computedAmount = Number(
                activeSourceRows
                    .reduce((sum, row) => sum + Number(row.amount || 0), 0)
                    .toFixed(2)
            );
            const effectiveIncluded = Boolean(item.included && item.bucket !== 'exclude' && hasActiveRows);
            return { ...item, source_rows: rowsWithRole, hasActiveRows, effectiveIncluded, computedAmount };
        })
    ), [items, roleSet]);

    const activeItems = computedItems.filter(item => item.bucket !== 'exclude');
    const excludedItems = computedItems.filter(item => item.bucket === 'exclude');

    const resolvedImportCodes = useMemo(() => {
        const set = new Set();
        for (const item of computedItems) {
            if (!item.effectiveIncluded) continue;
            if (item.bucket === 'fund' && item.selectedCode) set.add(item.selectedCode);
            if (item.bucket === 'risk_free') set.add('RiskFree');
        }
        return set;
    }, [computedItems]);

    const visibleUnmatched = useMemo(() => (
        (parsed?.unmatched_existing_holdings || []).filter(row => !resolvedImportCodes.has(row.code))
    ), [parsed, resolvedImportCodes]);

    const totals = useMemo(() => {
        let fundTotal = 0, riskFreeTotal = 0, cashTotal = 0, needsReview = 0, newPoolAdds = 0;
        let hasActiveCash = false;
        for (const item of computedItems) {
            if (!item.effectiveIncluded) continue;
            if (item.bucket === 'fund') {
                fundTotal += item.computedAmount;
                if (!item.selectedCode) needsReview += 1;
                else if (item.addToPool && !fundCodes.includes(item.selectedCode)) newPoolAdds += 1;
            } else if (item.bucket === 'risk_free') {
                riskFreeTotal += item.computedAmount;
            } else if (item.bucket === 'cash') {
                cashTotal += item.computedAmount;
                hasActiveCash = true;
            }
        }
        return {
            fundTotal: Number(fundTotal.toFixed(2)),
            riskFreeTotal: Number(riskFreeTotal.toFixed(2)),
            cashTotal: Number(cashTotal.toFixed(2)),
            hasActiveCash,
            needsReview,
            newPoolAdds
        };
    }, [computedItems, fundCodes]);

    const toggleItem = groupId => setItems(prev => prev.map(item => {
        if (item.group_id !== groupId) return item;
        const nextIncluded = !item.included;
        if (nextIncluded && item.bucket === 'exclude') {
            return { ...item, included: true, bucket: 'fund', selectedCode: null, selectedName: null };
        }
        return { ...item, included: nextIncluded };
    }));

    const changeBucket = (groupId, nextBucket) => setItems(prev => prev.map(item => {
        if (item.group_id !== groupId) return item;
        const included = nextBucket !== 'exclude';
        const hasRealFund = item.matched_code && !['Cash', 'RiskFree'].includes(item.matched_code);
        const selectedCode = nextBucket === 'cash' ? 'Cash'
            : nextBucket === 'risk_free' ? 'RiskFree'
                : (nextBucket === 'fund' && hasRealFund ? item.matched_code : null);
        const selectedName = nextBucket === 'cash' ? 'Cash'
            : nextBucket === 'risk_free' ? 'RiskFree'
                : (nextBucket === 'fund' && hasRealFund ? item.matched_name : null);
        return { ...item, bucket: nextBucket, included, selectedCode, selectedName };
    }));

    const pickCandidate = (groupId, cand) => setItems(prev => prev.map(item => (
        item.group_id === groupId ? {
            ...item,
            bucket: 'fund',
            included: true,
            selectedCode: cand.code,
            selectedName: cand.name,
            asset_category: cand.asset_category || item.asset_category,
            addToPool: !fundCodes.includes(cand.code)
        } : item
    )));

    const toggleAddToPool = groupId => setItems(prev => prev.map(item => (
        item.group_id === groupId ? { ...item, addToPool: !item.addToPool } : item
    )));

    const toggleSourceRow = (groupId, rowId) => setItems(prev => prev.map(item => (
        item.group_id === groupId ? {
            ...item,
            source_rows: item.source_rows.map(row => (
                row.row_id === rowId ? { ...row, included: !row.included } : row
            ))
        } : item
    )));

    const toggleRole = role => setSelectedRoles(prev => (
        prev.includes(role) ? prev.filter(item => item !== role) : [...prev, role]
    ));

    const handleConfirm = () => {
        if (totals.needsReview > 0) return;
        const byCode = new Map();
        let riskFreeAmount = null;
        let hasCash = false;

        for (const item of computedItems) {
            if (!item.effectiveIncluded) continue;
            if (item.bucket === 'fund' && item.selectedCode) {
                const prev = byCode.get(item.selectedCode);
                if (prev) {
                    prev.amount = Number((prev.amount + item.computedAmount).toFixed(2));
                    prev.addToPool = prev.addToPool || Boolean(item.addToPool);
                } else {
                    byCode.set(item.selectedCode, {
                        code: item.selectedCode,
                        name: item.selectedName || item.matched_name || item.raw_name,
                        amount: item.computedAmount,
                        assetCategory: item.asset_category,
                        addToPool: Boolean(item.addToPool)
                    });
                }
            } else if (item.bucket === 'risk_free') {
                riskFreeAmount = Number(((riskFreeAmount || 0) + item.computedAmount).toFixed(2));
            } else if (item.bucket === 'cash') {
                hasCash = true;
            }
        }

        const activeUnmatchedDecisions = Object.fromEntries(
            visibleUnmatched.map(row => [row.code, unmatchedDecisions[row.code] || 'keep'])
        );

        onConfirmImport({
            fundEntries: [...byCode.values()],
            riskFreeAmount,
            cashAmount: totals.cashTotal,
            applyCash: applyCash && hasCash && totals.cashTotal > 0,
            unmatchedDecisions: activeUnmatchedDecisions
        });
        requestClose();
    };

    if (!open) return null;

    return (
        <div className="import-modal-overlay" onMouseDown={e => { if (e.target === e.currentTarget) requestClose(); }}>
            <section
                className="import-modal"
                role="dialog"
                aria-modal="true"
                aria-labelledby="holdings-import-title"
            >
                <header className="import-modal-head">
                    <div>
                        <h3 id="holdings-import-title">
                            <FileSpreadsheet size={18} aria-hidden="true" />
                            {t('import_title')}
                        </h3>
                        <p className="panel-copy">{t('import_subtitle')}</p>
                    </div>
                    <button ref={closeRef} type="button" className="agent-icon-btn" aria-label={t('import_close')} onClick={requestClose}>
                        <X size={18} />
                    </button>
                </header>

                <div className="import-modal-body">
                    {error && <div role="alert" className="inline-alert inline-alert-danger">{error}</div>}

                    {!parsed ? (
                        <div className="import-input-stage">
                            <div className="import-tabs" role="tablist">
                                <button
                                    type="button"
                                    role="tab"
                                    aria-selected={tab === 'csv'}
                                    className={`import-tab-btn${tab === 'csv' ? ' is-active' : ''}`}
                                    onClick={() => { setTab('csv'); setError(''); }}
                                >
                                    <Upload size={14} aria-hidden="true" />
                                    {t('import_tab_csv')}
                                </button>
                                <button
                                    type="button"
                                    role="tab"
                                    aria-selected={tab === 'text'}
                                    className={`import-tab-btn${tab === 'text' ? ' is-active' : ''}`}
                                    disabled={readingFile}
                                    onClick={() => { setTab('text'); setError(''); }}
                                >
                                    <Sparkles size={14} aria-hidden="true" />
                                    {t('import_tab_text')}
                                </button>
                            </div>

                            {tab === 'csv' ? (
                                <div className="import-upload-box">
                                    <label className="form-label" htmlFor="holdings-csv-file">{t('import_file_label')}</label>
                                    <input
                                        id="holdings-csv-file"
                                        type="file"
                                        accept=".csv,.txt,.tsv"
                                        disabled={readingFile || loading}
                                        onChange={handleFileChange}
                                    />
                                    {fileName && (
                                        <p className={readingFile ? 'ledger-meta-note wait-indicator' : 'ledger-meta-note'}>
                                            {t('import_file_selected').replace('{name}', fileName)}
                                        </p>
                                    )}
                                </div>
                            ) : (
                                <div className="form-group">
                                    <label className="form-label" htmlFor="holdings-paste-text">{t('import_text_label')}</label>
                                    <textarea
                                        id="holdings-paste-text"
                                        className="form-input import-textarea"
                                        rows={6}
                                        value={rawContent}
                                        onChange={e => setRawContent(e.target.value)}
                                        placeholder={t('import_text_placeholder')}
                                    />
                                </div>
                            )}

                            <div className="import-ai-box">
                                <label className="checkbox-label">
                                    <input type="checkbox" checked={useAi} onChange={e => setUseAi(e.target.checked)} />
                                    <span>{t('import_use_ai_label')}</span>
                                </label>
                                {useAi && (
                                    <label className="import-provider-row">
                                        <span>{t('import_provider_label')}</span>
                                        <select className="form-input" value={provider} onChange={e => setProvider(e.target.value)}>
                                            <option value="gemini">Google Gemini</option>
                                            <option value="openai">OpenAI / Compatible</option>
                                        </select>
                                    </label>
                                )}
                                <p className="field-help">{t('import_ai_privacy_note')}</p>
                            </div>
                        </div>
                    ) : (
                        <div className="import-review-stage">
                            {(parsed.available_months?.length > 0 || parsed.available_roles?.length > 0) && (
                                <div className="import-filter-bar">
                                    {parsed.available_months?.length > 0 && (
                                        <label className="import-month-picker">
                                            <span className={loading ? 'wait-indicator' : undefined}>{t('import_month_label')}</span>
                                            <select
                                                className="form-input"
                                                value={parsed.selected_month || ''}
                                                disabled={loading}
                                                onChange={e => void runParse(e.target.value)}
                                            >
                                                {parsed.available_months.map(month => (
                                                    <option key={month} value={month}>{month}</option>
                                                ))}
                                            </select>
                                        </label>
                                    )}
                                    {parsed.available_roles?.length > 0 && (
                                        <div className="import-role-chips">
                                            <span>{t('import_roles_label')}</span>
                                            <div>
                                                {parsed.available_roles.map(role => (
                                                    <label key={role} className={`import-role-chip${selectedRoles.includes(role) ? ' is-selected' : ''}`}>
                                                        <input
                                                            type="checkbox"
                                                            checked={selectedRoles.includes(role)}
                                                            onChange={() => toggleRole(role)}
                                                        />
                                                        <span>{role}</span>
                                                    </label>
                                                ))}
                                            </div>
                                        </div>
                                    )}
                                </div>
                            )}

                            {!parsed.catalog_available && (
                                <div role="status" className="inline-alert inline-alert-warning">{t('import_catalog_offline_warn')}</div>
                            )}
                            {parsed.ai_status === 'applied' && (
                                <div role="status" className="import-status-note">{t('import_ai_status_applied')}</div>
                            )}
                            {parsed.ai_status === 'unconfigured' && (
                                <div role="status" className="import-status-note">{t('import_ai_status_unconfigured')}</div>
                            )}
                            {parsed.ai_status === 'failed_fallback' && (
                                <div role="status" className="import-status-note">{t('import_ai_status_failed')}</div>
                            )}

                            <div className="import-kpi-grid">
                                <div className="import-kpi"><span>{t('import_kpi_funds')}</span><strong>{money(totals.fundTotal)}</strong></div>
                                <div className="import-kpi"><span>{t('import_kpi_risk_free')}</span><strong>{money(totals.riskFreeTotal)}</strong></div>
                                <div className="import-kpi"><span>{t('import_kpi_cash')}</span><strong>{money(totals.cashTotal)}</strong></div>
                                <div className={`import-kpi${totals.needsReview > 0 ? ' is-warn' : ''}`}>
                                    <span>{t('import_kpi_needs_review')}</span>
                                    <strong>{totals.needsReview}</strong>
                                </div>
                            </div>

                            {totals.needsReview > 0 && (
                                <div role="alert" className="inline-alert inline-alert-warning">
                                    <AlertTriangle size={15} aria-hidden="true" />
                                    <span>{t('import_review_notice')}</span>
                                </div>
                            )}

                            <HoldingsImportReviewList
                                items={activeItems}
                                fundCodes={fundCodes}
                                onToggleItem={toggleItem}
                                onChangeBucket={changeBucket}
                                onPickCandidate={pickCandidate}
                                onToggleAddToPool={toggleAddToPool}
                                onToggleSourceRow={toggleSourceRow}
                            />

                            {excludedItems.length > 0 && (
                                <details className="workbench-drawer">
                                    <summary>{t('import_excluded_drawer_toggle').replace('{count}', excludedItems.length)}</summary>
                                    <div className="drawer-content">
                                        <HoldingsImportReviewList
                                            items={excludedItems}
                                            fundCodes={fundCodes}
                                            onToggleItem={toggleItem}
                                            onChangeBucket={changeBucket}
                                            onPickCandidate={pickCandidate}
                                            onToggleAddToPool={toggleAddToPool}
                                            onToggleSourceRow={toggleSourceRow}
                                        />
                                    </div>
                                </details>
                            )}

                            {visibleUnmatched.length > 0 && (
                                <div className="import-unmatched-box">
                                    <h4>{t('import_unmatched_title')}</h4>
                                    <p className="field-help">{t('import_unmatched_desc')}</p>
                                    <ul>
                                        {visibleUnmatched.map(row => (
                                            <li key={row.code}>
                                                <span><strong>{row.name}</strong> <span className="asset-code">{row.code}</span></span>
                                                <div className="import-unmatched-radios">
                                                    <label>
                                                        <input
                                                            type="radio"
                                                            name={`unmatched-${row.code}`}
                                                            checked={(unmatchedDecisions[row.code] || 'keep') === 'keep'}
                                                            onChange={() => setUnmatchedDecisions(prev => ({ ...prev, [row.code]: 'keep' }))}
                                                        />
                                                        {t('import_unmatched_keep').replace('{amount}', money(row.current_amount))}
                                                    </label>
                                                    <label>
                                                        <input
                                                            type="radio"
                                                            name={`unmatched-${row.code}`}
                                                            checked={unmatchedDecisions[row.code] === 'zero'}
                                                            onChange={() => setUnmatchedDecisions(prev => ({ ...prev, [row.code]: 'zero' }))}
                                                        />
                                                        {t('import_unmatched_zero')}
                                                    </label>
                                                </div>
                                            </li>
                                        ))}
                                    </ul>
                                </div>
                            )}

                            {hasConfirmedTarget && totals.newPoolAdds > 0 && (
                                <div role="status" className="inline-alert inline-alert-warning">
                                    {t('import_target_protect_notice')}
                                </div>
                            )}

                            {totals.hasActiveCash && totals.cashTotal > 0 && (
                                <label className="checkbox-label import-cash-toggle">
                                    <input type="checkbox" checked={applyCash} onChange={e => setApplyCash(e.target.checked)} />
                                    <span>{t('import_update_cash_toggle').replace('{amount}', money(totals.cashTotal))}</span>
                                </label>
                            )}
                        </div>
                    )}
                </div>

                <footer className="import-modal-foot">
                    {!parsed ? (
                        <>
                            <button type="button" className="btn btn-secondary" onClick={requestClose}>{t('import_close')}</button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                aria-busy={loading}
                                disabled={readingFile || loading || !rawContent.trim()}
                                onClick={() => void runParse(null)}
                            >
                                <Sparkles size={15} aria-hidden="true" />
                                <span>{t(loading ? 'import_parsing_btn' : 'import_parse_btn')}</span>
                            </button>
                        </>
                    ) : (
                        <>
                            <button type="button" className="btn btn-secondary" onClick={() => { setParsed(null); setError(''); }}>
                                {t('import_back_btn')}
                            </button>
                            <button
                                type="button"
                                className="btn btn-primary"
                                disabled={loading || totals.needsReview > 0}
                                onClick={handleConfirm}
                            >
                                <Check size={15} aria-hidden="true" />
                                <span>
                                    {totals.needsReview > 0
                                        ? t('import_confirm_blocked_btn').replace('{count}', totals.needsReview)
                                        : t('import_confirm_btn')}
                                </span>
                            </button>
                        </>
                    )}
                </footer>
            </section>
        </div>
    );
}
