import React, { useEffect, useState } from 'react';
import { Check, Eye, EyeOff, PlugZap, Trash2 } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import { agentRequest } from './agentTransport';

const PRESETS = {
    gemini: ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-2.0-flash'],
    openai: ['gpt-4.1-mini', 'gpt-4.1', 'o4-mini']
};

function providerDraft(info, name) {
    return {
        api_key: '',
        clear_api_key: false,
        model: info?.model || info?.default_model || PRESETS[name][0],
        base_url: info?.base_url || '',
        use_system_proxy: Boolean(info?.use_system_proxy)
    };
}

export default function AgentSettingsPanel({
    status, initialProvider = 'gemini', switchLocked, onSaved
}) {
    const { t } = useLanguage();
    const label = key => t('agent_' + key);
    const [tab, setTab] = useState(initialProvider || 'gemini');
    const [defaultProvider, setDefaultProvider] = useState(status?.default_provider || 'gemini');
    const [drafts, setDrafts] = useState(() => ({
        gemini: providerDraft(status?.providers?.gemini, 'gemini'),
        openai: providerDraft(status?.providers?.openai, 'openai')
    }));
    const [showKey, setShowKey] = useState(false);
    const [busy, setBusy] = useState({ save: false, test: false });
    const [feedback, setFeedback] = useState(null);

    useEffect(() => {
        if (!status?.providers) return;
        setDefaultProvider(status.default_provider || 'gemini');
        setDrafts({
            gemini: providerDraft(status.providers.gemini, 'gemini'),
            openai: providerDraft(status.providers.openai, 'openai')
        });
    }, [status]);

    const current = drafts[tab];
    const meta = status?.providers?.[tab];
    const edit = patch => {
        setFeedback(null);
        setDrafts(prev => ({ ...prev, [tab]: { ...prev[tab], ...patch } }));
    };

    const buildPayload = () => ({
        default_provider: defaultProvider,
        providers: Object.fromEntries(['gemini', 'openai'].map(name => {
            const d = drafts[name];
            return [name, {
                ...(d.api_key.trim() ? { api_key: d.api_key.trim() } : {}),
                ...(d.clear_api_key ? { clear_api_key: true } : {}),
                model: d.model.trim(),
                base_url: d.base_url.trim(),
                use_system_proxy: Boolean(d.use_system_proxy)
            }];
        }))
    });

    async function save(event) {
        if (event) event.preventDefault();
        setBusy(prev => ({ ...prev, save: true }));
        setFeedback(null);
        try {
            const response = await agentRequest('/settings', 'PUT', buildPayload());
            const updated = await response.json();
            onSaved?.(updated, tab);
            setFeedback({ type: 'success', text: label('savedSuccess') });
            return updated;
        } catch (err) {
            setFeedback({ type: 'error', text: `${label(err.code || 'error')}${err.code ? ` · ${err.code}` : ''}` });
            return null;
        } finally {
            setBusy(prev => ({ ...prev, save: false }));
        }
    }

    async function runTest() {
        setBusy(prev => ({ ...prev, test: true }));
        setFeedback(null);
        try {
            const needsEnvModelSave = Boolean(meta?.key_source && meta.key_source !== 'none' && !meta?.model && current.model.trim());
            const hasEdits = Boolean(current.api_key.trim() || current.clear_api_key || needsEnvModelSave
                || defaultProvider !== (status?.default_provider || 'gemini')
                || current.model.trim() !== (meta?.model || meta?.default_model || PRESETS[tab][0])
                || current.base_url.trim() !== (meta?.base_url || '')
                || Boolean(current.use_system_proxy) !== Boolean(meta?.use_system_proxy));
            if (hasEdits) {
                const updated = await agentRequest('/settings', 'PUT', buildPayload()).then(r => r.json());
                onSaved?.(updated, tab);
            }
            const response = await agentRequest('/test', 'POST', { provider: tab });
            const result = await response.json();
            if (result.ok) {
                const ms = result.latency_ms != null ? ` (${result.latency_ms} ms)` : '';
                setFeedback({ type: 'success', text: `${label('testOk')} · ${result.model}${ms}` });
            } else {
                const reasonKey = `test_${result.detail}`;
                const detail = t('agent_' + reasonKey) !== 'agent_' + reasonKey ? label(reasonKey) : result.detail;
                setFeedback({ type: 'error', text: `${label('testFailed')} · ${detail}` });
            }
        } catch (err) {
            setFeedback({ type: 'error', text: `${label('testFailed')} · ${err.code || 'ERROR'}` });
        } finally {
            setBusy(prev => ({ ...prev, test: false }));
        }
    }

    const sourceKey = meta?.key_source === 'local' ? 'keySourceLocal'
        : meta?.key_source === 'env' ? 'keySourceEnv' : 'keySourceNone';

    return (
        <form className="agent-settings" onSubmit={save}>
            <header className="agent-settings-head">
                <h3>{label('settingsTitle')}</h3>
                <p>{label('settingsSubtitle')}</p>
            </header>

            <div className="agent-seg" role="tablist" aria-label={label('provider')}>
                {['gemini', 'openai'].map(name => {
                    const active = tab === name;
                    const ready = status?.providers?.[name]?.configured;
                    return (
                        <button key={name} type="button" role="tab" aria-selected={active}
                            className={`agent-seg-btn ${active ? 'is-active' : ''}`}
                            onClick={() => { setTab(name); setFeedback(null); }}>
                            <span>{name === 'gemini' ? 'Google Gemini' : 'OpenAI'}</span>
                            <span className={`agent-pill ${ready ? 'is-ready' : ''}`}>
                                {label(ready ? 'configuredBadge' : 'unconfiguredBadge')}
                            </span>
                        </button>
                    );
                })}
            </div>

            <div className="agent-default-row">
                <span>{label('defaultProviderLabel')}: <strong>{defaultProvider === 'gemini' ? 'Google Gemini' : 'OpenAI'}</strong></span>
                <button type="button" className="agent-ghost-btn"
                    disabled={defaultProvider === tab}
                    onClick={() => { setDefaultProvider(tab); setFeedback(null); }}>
                    {defaultProvider === tab ? <><Check size={14} />{label('isDefaultBadge')}</> : label('setAsDefault')}
                </button>
            </div>

            <div className="agent-field">
                <div className="agent-field-head">
                    <label htmlFor="agent-api-key">{label('apiKeyLabel')}</label>
                    <span className="agent-key-meta">
                        {label(sourceKey)}{meta?.api_key_masked ? ` · ${meta.api_key_masked}` : ''}
                    </span>
                </div>
                <div className="agent-key-row">
                    <input id="agent-api-key" type={showKey ? 'text' : 'password'} autoComplete="off"
                        value={current.api_key}
                        onChange={e => edit({ api_key: e.target.value, clear_api_key: false })}
                        placeholder={meta?.api_key_masked && !current.clear_api_key ? label('apiKeyKeepPlaceholder') : label('apiKeyPlaceholder')} />
                    <button type="button" className="agent-icon-btn" aria-label={label(showKey ? 'hideKey' : 'showKey')}
                        onClick={() => setShowKey(prev => !prev)}>
                        {showKey ? <EyeOff size={15} /> : <Eye size={15} />}
                    </button>
                    {meta?.key_source === 'local' && !current.clear_api_key && (
                        <button type="button" className="agent-icon-btn is-danger" aria-label={label('clearKey')}
                            title={label('clearKey')} onClick={() => edit({ api_key: '', clear_api_key: true })}>
                            <Trash2 size={15} />
                        </button>
                    )}
                </div>
                {current.clear_api_key && <small className="agent-field-hint is-warn">{label('keyCleared')}</small>}
            </div>

            <div className="agent-field">
                <label htmlFor="agent-model-input">{label('model')}</label>
                <input id="agent-model-input" type="text" value={current.model}
                    onChange={e => edit({ model: e.target.value })} placeholder={label('modelPlaceholder')} />
                <div className="agent-chip-row" aria-label={label('modelPresets')}>
                    {PRESETS[tab].map(preset => (
                        <button key={preset} type="button"
                            className={`agent-chip ${current.model === preset ? 'is-selected' : ''}`}
                            onClick={() => edit({ model: preset })}>
                            {preset}
                        </button>
                    ))}
                </div>
            </div>

            <details className="agent-network-box">
                <summary>{label('networkSection')}</summary>
                <div className="agent-network-body">
                    <div className="agent-field">
                        <label htmlFor="agent-base-url">{label('baseUrlLabel')}</label>
                        <input id="agent-base-url" type="url" value={current.base_url}
                            onChange={e => edit({ base_url: e.target.value })}
                            placeholder={label(tab === 'gemini' ? 'baseUrlPlaceholderGemini' : 'baseUrlPlaceholderOpenai')} />
                    </div>
                    <label className="agent-switch-row">
                        <input type="checkbox" checked={current.use_system_proxy}
                            onChange={e => edit({ use_system_proxy: e.target.checked })} />
                        <span>{label('useSystemProxy')}</span>
                    </label>
                </div>
            </details>

            <p className="agent-auth-note">{label('authNotice')}</p>

            {feedback && (
                <div role="status" className={`agent-feedback is-${feedback.type}`}>
                    {feedback.text}
                </div>
            )}

            <div className="agent-settings-actions">
                <button type="button" className="agent-ghost-btn"
                    disabled={busy.save || busy.test || switchLocked} onClick={runTest}>
                    <PlugZap size={15} />{label(busy.test ? 'testingConnection' : 'testConnection')}
                </button>
                <div className="agent-settings-submit">
                    <button type="submit" className="agent-send" disabled={busy.save || busy.test || switchLocked}>
                        {label(busy.save ? 'savingSettings' : 'saveSettings')}
                    </button>
                </div>
            </div>
        </form>
    );
}
