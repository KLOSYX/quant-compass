import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useLanguage } from '../../LanguageContext';
import { agentRequest } from './agentTransport';

export function useCodexLogin(status, onRetry) {
    const [id, setId] = useState(status?.pending_login);
    const [url, setUrl] = useState('');
    const [phase, setPhase] = useState(status?.pending_login ? 'waiting' : 'idle');
    const retry = useRef(onRetry);
    retry.current = onRetry;
    const active = useRef(true);
    useEffect(() => {
        active.current = true;
        return () => { active.current = false; };
    }, []);
    useEffect(() => {
        if (status?.pending_login && phase === 'idle') {
            setId(status.pending_login);
            setPhase('waiting');
        }
    }, [status, phase]);

    const receive = useCallback((result, popup) => {
        if (result.state === 'completed') {
            setPhase('idle');
            setId(null);
            setUrl('');
            retry.current();
        } else if (result.state === 'waiting') {
            const link = new URL(result.auth_url);
            if (link.origin !== 'https://auth.openai.com' || link.username || link.password) throw new Error();
            setId(result.id);
            setUrl(link.href);
            setPhase('waiting');
            if (popup && !popup.closed) popup.location.replace(link.href);
        } else {
            setUrl('');
            setPhase(result.state);
        }
    }, []);

    useEffect(() => {
        if (!id || phase !== 'waiting') return undefined;
        const controller = new AbortController();
        let timer;
        async function poll() {
            try {
                const response = await agentRequest('/login/' + id, 'GET', undefined, controller.signal);
                const result = await response.json();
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
            const response = await agentRequest('/login', 'POST', {});
            const result = await response.json();
            if (active.current) receive(result, popup);
            else popup?.close();
        } catch (error) {
            popup?.close();
            if (active.current) setPhase(error.code === 'TURN_ACTIVE' ? 'busy' : 'failed');
        }
    }

    async function cancel() {
        setPhase('cancelling');
        try {
            const response = await agentRequest('/login/' + id, 'DELETE');
            const result = await response.json();
            if (active.current) receive(result);
        } catch {
            if (active.current) setPhase('failed');
        }
    }

    const waiting = phase === 'waiting' || phase === 'cancelling';
    return { phase, url, waiting, signIn, cancel, onRetry };
}

export default function AgentSettingsPanel({ status, login, pendingIntent }) {
    const { t } = useLanguage();
    const label = key => t('agent_' + key);
    const { phase, url, waiting, signIn, cancel, onRetry } = login;
    return <section className="agent-onboarding">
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
                {['failed','expired','busy','cancelled'].includes(phase) &&
                    <p role="status">{label('login_' + phase)}</p>}
                <button type="button" className="agent-send" disabled={phase === 'starting'} aria-busy={phase === 'starting'} onClick={signIn}>
                    {label(phase === 'starting' ? 'loginStarting' : status.configured ? 'loginAgain' : 'loginChatGPT')}
                </button>
            </>}
        {!status?.configured && <p className="agent-onboarding-footnote">{label('offline')}</p>}
    </section>;
}
