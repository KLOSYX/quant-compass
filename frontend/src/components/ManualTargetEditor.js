import React, { useState } from 'react';
import { useLanguage } from '../LanguageContext';

export default function ManualTargetEditor({ fundCodes, fundNames, substitutes, base, onPreview, onStartEdit }) {
    const { t } = useLanguage();
    const [draft, setDraft] = useState(null);
    const toggle = () => {
        if (draft) {
            setDraft(null);
            return;
        }
        const codes = new Set(fundCodes);
        if (base?.weights?.RiskFree !== undefined) codes.add('RiskFree');
        setDraft(Object.fromEntries([...codes].map(code => [
            code, substitutes[code] ? '0' : String(Number(((base?.weights?.[code] ?? 0) * 100).toPrecision(15)))
        ])));
        onStartEdit();
    };
    const values = Object.values(draft || {}).map(value => value === '' ? NaN : Number(value));
    const total = values.reduce((sum, value) => sum + value, 0);
    const valid = values.every(value => Number.isFinite(value) && value >= 0)
        && Math.abs(total - 100) <= 1e-8;
    const preview = () => {
        if (!valid) return;
        const weights = Object.fromEntries(Object.entries(draft)
            .filter(([code, value]) => code !== 'RiskFree' || fundCodes.includes(code) || Number(value) !== 0)
            .map(([code, value]) => [code, Number(value) / 100]));
        onPreview({ weights, target_source: 'manual', risk: null, return: null });
        setDraft(null);
    };
    return (
        <div className="manual-target">
            <button type="button" className="text-link-btn" aria-expanded={Boolean(draft)} onClick={toggle}>
                {t('manual_target_editor')}
            </button>
            {draft && <fieldset className="manual-target-fields">
                <legend>{t('manual_weights')}</legend>
                <div className="settings-fields">
                    {Object.entries(draft).map(([code, value]) => (
                        <label className="form-group" key={code}>
                            {fundNames[code] ? `${fundNames[code]} (${code})` : code} (%)
                            <input type="number" className="form-input" min="0" max="100" step="any" value={value}
                                disabled={Boolean(substitutes[code])}
                                onChange={event => setDraft({ ...draft, [code]: event.target.value })} />
                            {substitutes[code] && <small>{t('manual_substitute_zero').replace('{primary}', substitutes[code])}</small>}
                        </label>
                    ))}
                </div>
                {draft.RiskFree !== undefined && !fundCodes.includes('RiskFree') && <p>{t('manual_retire_riskfree')}</p>}
                <p aria-live="polite">{t('manual_total')} {Number.isFinite(total) ? `${Number(total.toFixed(8))}%` : '—'}
                    {!valid && <span className="metric-warning"> · {t('manual_invalid')}</span>}
                </p>
                <button type="button" className="btn" disabled={!valid} onClick={preview}>{t('manual_preview')}</button>
            </fieldset>}
        </div>
    );
}
