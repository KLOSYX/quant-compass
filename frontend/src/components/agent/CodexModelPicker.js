import React, { useState } from 'react';
import { useLanguage } from '../../LanguageContext';

const preferenceKey = 'quantCompass.agent.codex.selection';

function savedChoice() {
    try {
        const value = JSON.parse(localStorage.getItem(preferenceKey));
        return typeof value?.model === 'string' ? value : null;
    } catch { return null; }
}

export function useCodexSelection(status) {
    const [saved, setSaved] = useState(savedChoice);
    const models = status?.models || [];
    const selected = saved ? models.find(row => row.model === saved.model)
        : models.find(row => row.is_default) || models[0];
    const effort = saved ? saved.effort : selected?.default_effort;
    const invalid = Boolean(saved && (!selected || (selected.efforts.length
        ? !selected.efforts.includes(effort) : effort != null)));
    function choose(row, nextEffort = row?.default_effort) {
        const value = row ? {model:row.model, effort:nextEffort} : null;
        setSaved(value);
        try {
            if (value) localStorage.setItem(preferenceKey, JSON.stringify(value));
            else localStorage.removeItem(preferenceKey);
        } catch { /* Keep the current choice in memory. */ }
    }
    const options = selected && !invalid ? {model:selected.model, effort} : {};
    return {models, selected, effort, choose, options, invalid};
}

export default function CodexModelPicker({ selection, disabled, onReload }) {
    const { t, language } = useLanguage();
    const { models, selected, effort, choose, invalid } = selection;
    const label = key => t('agent_' + key);
    const efforts = selected?.efforts || [];
    const levels = language === 'zh'
        ? { none:'无', minimal:'最低', low:'低', medium:'中', high:'高', xhigh:'特高', max:'最大', ultra:'超高', persistent:'持续' }
        : { none:'None', minimal:'Minimal', low:'Low', medium:'Medium', high:'High', xhigh:'Extra high', max:'Max', ultra:'Ultra', persistent:'Persistent' };
    if (!models.length) return <div className="codex-model-notice">
        <span>{label(invalid ? 'selectionUnavailable' : 'modelListUnavailable')}</span>
        <button type="button" disabled={disabled} onClick={onReload}>{label('retry')}</button>
        {invalid && <button type="button" disabled={disabled} onClick={() => choose(null)}>{label('useDefault')}</button>}
    </div>;
    const modelName = selected?.label || label('pickModel');
    return <>
        <div className="codex-model-picker">
            <select aria-label={label('model')} title={label('model') + ' · ' + modelName} data-label={modelName}
                disabled={disabled} value={selected?.model || ''} onChange={e => choose(models.find(row => row.model === e.target.value))}>
                {!selected && <option value="" disabled>{label('pickModel')}</option>}
                {models.map(row => <option key={row.model} value={row.model}>{row.label}</option>)}
            </select>
            <select aria-label={label('effort')} title={label('effort')} disabled={disabled || !efforts.length} value={invalid ? '' : effort || ''}
                onChange={e => choose(selected, e.target.value)}>
                {(!efforts.length || invalid) && <option value="" disabled>{label(efforts.length ? 'pickEffort' : 'fixedEffort')}</option>}
                {efforts.map(level => <option key={level} value={level}>{levels[level] || level}</option>)}
            </select>
        </div>
        {invalid && <div className="codex-model-notice" role="status">
            <span>{label('selectionUnavailable')}</span>
            <button type="button" disabled={disabled} onClick={() => choose(null)}>{label('useDefault')}</button>
        </div>}
    </>;
}
