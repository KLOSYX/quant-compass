import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useLanguage } from '../../LanguageContext';
import { agentRequest } from './agentTransport';

const PREF_KEY = 'quantCompass.agent.codex.selection';
const LEVELS = {
    zh: { none: '无', minimal: '最低', low: '低', medium: '中', high: '高', xhigh: '特高', max: '最大', ultra: '超高', persistent: '持续' },
    en: { none: 'None', minimal: 'Minimal', low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Max', ultra: 'Ultra', persistent: 'Persistent' }
};

function savedChoice() {
    try {
        const value = JSON.parse(localStorage.getItem(PREF_KEY));
        return typeof value?.model === 'string' ? value : null;
    } catch { return null; }
}

export function useCodexSelection(status) {
    const [saved, setSaved] = useState(savedChoice);
    const models = status?.models || [];
    const selected = saved ? models.find(row => row.model === saved.model) : models.find(row => row.is_default) || models[0];
    const effort = saved ? saved.effort : selected?.default_effort;
    const invalid = Boolean(saved && (!selected || (selected.efforts.length ? !selected.efforts.includes(effort) : effort != null)));

    function choose(row, nextEffort = row?.default_effort) {
        const value = row ? { model: row.model, effort: nextEffort } : null;
        setSaved(value);
        try {
            if (value) localStorage.setItem(PREF_KEY, JSON.stringify(value));
            else localStorage.removeItem(PREF_KEY);
        } catch { /* Keep in memory. */ }
    }
    return { models, selected, effort, choose, options: selected && !invalid ? { model: selected.model, effort } : {}, invalid };
}

export function CodexModelPicker({ selection, disabled, onReload }) {
    const { t, language } = useLanguage();
    const { models, selected, effort, choose, invalid } = selection;
    const label = key => t(`agent_${key}`);
    const efforts = selected?.efforts || [];
    const levels = LEVELS[language === 'zh' ? 'zh' : 'en'];

    if (!models.length) {
        return (
            <div className="codex-model-notice">
                <span>{label(invalid ? 'selectionUnavailable' : 'modelListUnavailable')}</span>
                <button type="button" disabled={disabled} onClick={onReload}>{label('retry')}</button>
                {invalid && <button type="button" disabled={disabled} onClick={() => choose(null)}>{label('useDefault')}</button>}
            </div>
        );
    }

    const modelName = selected?.label || label('pickModel');
    return (
        <>
            <div className="codex-model-picker">
                <select aria-label={label('model')} title={`${label('model')} · ${modelName}`} data-label={modelName} disabled={disabled} value={selected?.model || ''} onChange={e => choose(models.find(row => row.model === e.target.value))}>
                    {!selected && <option value="" disabled>{label('pickModel')}</option>}
                    {models.map(row => <option key={row.model} value={row.model}>{row.label}</option>)}
                </select>
                <select aria-label={label('effort')} title={label('effort')} disabled={disabled || !efforts.length} value={invalid ? '' : effort || ''} onChange={e => choose(selected, e.target.value)}>
                    {(!efforts.length || invalid) && <option value="" disabled>{label(efforts.length ? 'pickEffort' : 'fixedEffort')}</option>}
                    {efforts.map(level => <option key={level} value={level}>{levels[level] || level}</option>)}
                </select>
            </div>
            {invalid && (
                <div className="codex-model-notice" role="status">
                    <span>{label('selectionUnavailable')}</span>
                    <button type="button" disabled={disabled} onClick={() => choose(null)}>{label('useDefault')}</button>
                </div>
            )}
        </>
    );
}

export function useCodexLogin(status, onRetry) {
    const [id, setId] = useState(status?.pending_login);
    const [url, setUrl] = useState('');
    const [phase, setPhase] = useState(status?.pending_login ? 'waiting' : 'idle');
    const retry = useRef(onRetry);
    retry.current = onRetry;
    const active = useRef(true);

    useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
    useEffect(() => {
        if (status?.pending_login && phase === 'idle') {
            setId(status.pending_login);
            setPhase('waiting');
        }
    }, [status, phase]);

    const receive = useCallback((result, popup) => {
        if (result.state === 'completed') {
            setPhase('idle'); setId(null); setUrl(''); retry.current();
        } else if (result.state === 'waiting') {
            const link = new URL(result.auth_url);
            if (link.origin !== 'https://auth.openai.com' || link.username || link.password) throw new Error();
            setId(result.id); setUrl(link.href); setPhase('waiting');
            if (popup && !popup.closed) popup.location.replace(link.href);
        } else {
            setUrl(''); setPhase(result.state);
        }
    }, []);

    useEffect(() => {
        if (!id || phase !== 'waiting') return undefined;
        const controller = new AbortController();
        let timer;
        async function poll() {
            try {
                const res = await agentRequest(`/login/${id}`, 'GET', undefined, controller.signal);
                const result = await res.json();
                if (controller.signal.aborted) return;
                receive(result);
                if (result.state === 'waiting') timer = setTimeout(poll, 1500);
            } catch {
                if (!controller.signal.aborted) setPhase('failed');
            }
        }
        void poll();
        return () => { controller.abort(); clearTimeout(timer); };
    }, [id, phase, receive]);

    async function signIn() {
        const popup = window.open('about:blank', '_blank');
        if (popup) popup.opener = null;
        setPhase('starting');
        try {
            const result = await (await agentRequest('/login', 'POST', {})).json();
            if (active.current) receive(result, popup);
            else popup?.close();
        } catch (err) {
            popup?.close();
            if (active.current) setPhase(err.code === 'TURN_ACTIVE' ? 'busy' : 'failed');
        }
    }

    async function cancel() {
        setPhase('cancelling');
        try {
            const result = await (await agentRequest(`/login/${id}`, 'DELETE')).json();
            if (active.current) receive(result);
        } catch {
            if (active.current) setPhase('failed');
        }
    }

    return { phase, url, waiting: phase === 'waiting' || phase === 'cancelling', signIn, cancel, onRetry };
}

export const CodexMark = () => (
    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
            d="M5 5.5 11.5 12 5 18.5M13 18.5h6"
            stroke="currentColor"
            strokeWidth="2.6"
            strokeLinecap="round"
            strokeLinejoin="round"
        />
    </svg>
);

export function CodexTurnFooter({ turn, label, canEdit, onEdit }) {
    const [copyLabel, setCopyLabel] = useState('copyAnswer');
    const retry = ['failed', 'cancelled'].includes(turn.status) && turn.question;

    async function copy() {
        const reply = Object.values(turn.parts)
            .sort((a, b) => a.output_index - b.output_index || a.content_index - b.content_index)
            .map(part => part.text)
            .join('\n');
        try {
            await navigator.clipboard.writeText(reply);
            setCopyLabel('copied');
        } catch {
            setCopyLabel('copyFailed');
        }
    }

    return (
        <footer className="codex-turn-footer">
            <small className={`agent-turn-status is-${turn.status}`} role="status">
                {label(turn.status)}
                {turn.error && ` · ${turn.error}`}
            </small>
            {turn.model && <span>{[turn.model, turn.effort].filter(Boolean).join(' · ')}</span>}
            {turn.tokens != null && (
                <span title={label('lastTokens')}>{turn.tokens.toLocaleString()} tokens</span>
            )}
            {turn.status === 'completed' && Object.keys(turn.parts).length > 0 && (
                <button type="button" onClick={copy}>{label(copyLabel)}</button>
            )}
            {retry && (
                <button type="button" disabled={!canEdit} onClick={onEdit}>
                    {label('editRetry')}
                </button>
            )}
        </footer>
    );
}

export default function AgentSettingsPanel({ status, login, pendingIntent }) {
    const { t } = useLanguage();
    const label = key => t(`agent_${key}`);
    const { phase, url, waiting, signIn, cancel, onRetry } = login;
    return (
        <section className="agent-onboarding">
            <h3>{label('onboardingTitle')}</h3>
            {pendingIntent && <p className="agent-pending-intent">{label('pendingIntentHint').replace('{action}', pendingIntent)}</p>}
            {!status ? <p role="status" className="wait-indicator">{label('loading')}</p>
                : status.error ? <button type="button" onClick={onRetry}>{label('retry')}</button>
                    : !status.enabled ? <>
                        <p>{label('installHint')}</p>
                        <a href="https://developers.openai.com/codex/cli/" target="_blank" rel="noreferrer">{label('installCodex')}</a>
                        <button type="button" onClick={onRetry}>{label('retry')}</button>
                    </> : waiting ? <>
                        <p role="status" className={phase === 'waiting' ? 'wait-indicator' : undefined}>{label('loginWaiting')}</p>
                        {url && <a href={url} target="_blank" rel="noreferrer">{label('reopenLogin')}</a>}
                        <button type="button" onClick={cancel} disabled={phase === 'cancelling'} aria-busy={phase === 'cancelling'}>{label('cancelLogin')}</button>
                    </> : <>
                        <p>{label(status.configured ? 'alreadyConnected' : 'onboardingCopy')}</p>
                        {['failed', 'expired', 'busy', 'cancelled'].includes(phase) && <p role="status">{label(`login_${phase}`)}</p>}
                        <button type="button" className="agent-send" disabled={phase === 'starting'} aria-busy={phase === 'starting'} onClick={signIn}>
                            {label(phase === 'starting' ? 'loginStarting' : status.configured ? 'loginAgain' : 'loginChatGPT')}
                        </button>
                    </>}
            {!status?.configured && <p className="agent-onboarding-footnote">{label('offline')}</p>}
        </section>
    );
}
