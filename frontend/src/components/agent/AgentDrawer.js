import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Maximize2, MessageSquare, Minimize2, Send, Settings, Sparkles, Square, Trash2, X } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import { buildAgentContext, stages } from './AgentContextBuilder';
import { agentRequest, savedProvider, saveProvider } from './agentTransport';
import useAgentConversation from './useAgentConversation';
import AgentToolCard from './AgentToolCard';
import AgentSettingsPanel from './AgentSettingsPanel';
import '../../styles/agent.css';

const WIDE_STORAGE_KEY = 'quantCompass.agent.wide';

function storedWideMode() {
    try { return localStorage.getItem(WIDE_STORAGE_KEY) === 'true'; } catch { return false; }
}

export default function AgentDrawer({ workbench }) {
    const { language, t } = useLanguage();
    const [open, setOpen] = useState(false);
    const [view, setView] = useState('chat');
    const [wide, setWide] = useState(storedWideMode);
    const [status, setStatus] = useState(null);
    const [attempt, setAttempt] = useState(0);
    const [scope, setScope] = useState('auto');
    const [text, setText] = useState('');
    const trigger = useRef(null), dialog = useRef(null), closeButton = useRef(null), input = useRef(null);
    const openai = useAgentConversation('openai'), gemini = useAgentConversation('gemini');
    const [provider, setSelection] = useState(() => {
        if (gemini.ids.pending) return 'gemini';
        if (openai.ids.pending) return 'openai';
        const stored = savedProvider();
        return ['gemini', 'openai'].includes(stored) ? stored : null;
    });
    const activeProvider = provider || 'gemini';
    const conversation = activeProvider === 'openai' ? openai : gemini;
    const config = status?.providers
        ? status.providers[activeProvider]
        : (activeProvider === 'openai' ? status : null);
    const switchLocked = [openai, gemini].some(slot => slot.busy || slot.ids.pending || slot.deletePending);

    function choose(next) {
        if (!next || next === activeProvider || switchLocked) return;
        setText('');
        setSelection(next);
        saveProvider(next);
    }

    const context = buildAgentContext({ ...workbench, language });
    if (scope !== 'auto') context.stage = scope;
    const label = key => t('agent_' + key);
    const close = useCallback(() => { setOpen(false); trigger.current?.focus(); }, []);

    const toggleWide = () => {
        setWide(prev => {
            const next = !prev;
            try { localStorage.setItem(WIDE_STORAGE_KEY, String(next)); } catch { /* Ignore storage error */ }
            return next;
        });
    };

    useEffect(() => {
        if (!open) return undefined;
        closeButton.current?.focus();
        const controller = new AbortController();
        setStatus(null);
        agentRequest('/status', 'GET', undefined, controller.signal)
            .then(response => response.json())
            .then(result => {
                if (controller.signal.aborted) return;
                setStatus(result);
                setSelection(previous => {
                    if (previous) return previous;
                    if (!result.providers) return 'openai';
                    return result.default_provider || 'gemini';
                });
            })
            .catch(() => { if (!controller.signal.aborted) setStatus({ error: true }); });

        function keyboard(event) {
            if (event.key === 'Escape') { event.preventDefault(); close(); return; }
            if (event.key !== 'Tab' || !dialog.current) return;
            const focusable = [...dialog.current.querySelectorAll('button:not(:disabled),input:not(:disabled),select,textarea,summary,[tabindex="0"]')]
                .filter(element => !element.closest('details:not([open])') || element.tagName === 'SUMMARY');
            const first = focusable[0], last = focusable[focusable.length - 1];
            if (!dialog.current.contains(document.activeElement)) {
                event.preventDefault();
                (event.shiftKey ? last : first)?.focus();
                return;
            }
            if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
            if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
        }
        document.addEventListener('keydown', keyboard);
        return () => {
            controller.abort();
            document.removeEventListener('keydown', keyboard);
        };
    }, [open, attempt, close]);

    const enabled = Boolean(status?.enabled && config?.configured && activeProvider);
    const canSend = enabled && text.trim() && [...text.trim()].length <= 4000
        && !conversation.busy && !conversation.deletePending && !conversation.ids.pending && !conversation.lost;

    function submit(event) {
        if (event) event.preventDefault();
        if (!canSend) return;
        input.current?.focus();
        saveProvider(activeProvider);
        conversation.send(text, context, true);
        setText('');
    }

    function handleTextareaKeyDown(event) {
        if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent?.isComposing && event.keyCode !== 229) {
            event.preventDefault();
            submit();
        }
    }

    function handleSettingsSaved(updatedStatus, configuredTab) {
        setStatus(updatedStatus);
        const chosen = updatedStatus?.providers?.[configuredTab]?.configured
            ? configuredTab
            : (updatedStatus?.default_provider || configuredTab);
        if (!switchLocked && chosen) {
            setSelection(chosen);
            saveProvider(chosen);
        }
    }

    return <>
        <button type="button" className="agent-fab" ref={trigger} aria-label={label('open')}
            aria-controls="workbench-agent" aria-expanded={open} onClick={() => setOpen(true)}>
            <Sparkles size={17} aria-hidden="true" /><span>{label('open')}</span>
        </button>
        {open && <div className="agent-overlay" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
            <section className={`agent-drawer ${wide ? 'is-wide' : ''}`} id="workbench-agent" role="dialog" aria-modal="true"
                aria-labelledby="agent-title" ref={dialog}>
                <header className="agent-head">
                    <div className="agent-head-brand">
                        <span className="agent-head-mark" aria-hidden="true"><MessageSquare size={17} /></span>
                        <div className="agent-head-titles">
                            <h2 id="agent-title">{label('title')}</h2>
                            <span className={`agent-status-pill ${enabled ? 'is-online' : ''}`}>
                                {enabled
                                    ? `${activeProvider === 'gemini' ? 'Gemini' : 'OpenAI'}${config?.model ? ` · ${config.model}` : ''}`
                                    : label('unconfiguredBadge')}
                            </span>
                        </div>
                    </div>
                    <div className="agent-head-tools">
                        <button type="button" className={`agent-tool-btn ${view === 'settings' ? 'is-active' : ''}`}
                            aria-pressed={view === 'settings'}
                            onClick={() => setView(prev => prev === 'settings' ? 'chat' : 'settings')}>
                            <Settings size={15} /><span>{label(view === 'settings' ? 'chatTab' : 'settingsTab')}</span>
                        </button>
                        <button type="button" className="agent-icon-btn"
                            aria-label={label(wide ? 'standardMode' : 'wideMode')}
                            title={label(wide ? 'standardMode' : 'wideMode')}
                            onClick={toggleWide}>
                            {wide ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
                        </button>
                        <button ref={closeButton} type="button" className="agent-icon-btn" aria-label={label('close')} onClick={close}>
                            <X size={18} />
                        </button>
                    </div>
                </header>

                {view === 'settings' ? (
                    <div className="agent-body">
                        <AgentSettingsPanel
                            status={status?.error ? null : status}
                            initialProvider={activeProvider}
                            switchLocked={switchLocked}
                            onSaved={handleSettingsSaved}
                        />
                    </div>
                ) : <>
                    <div className="agent-body">
                        {status?.error ? (
                            <div className="agent-notice is-danger" role="alert">
                                <p>{label('statusError')}</p>
                                <div className="agent-notice-actions">
                                    <button type="button" onClick={() => setAttempt(n => n + 1)}>{label('retry')}</button>
                                    <button type="button" onClick={() => setView('settings')}>{label('openSettings')}</button>
                                </div>
                            </div>
                        ) : !status ? (
                            <p className="agent-loading" role="status">{label('loading')}</p>
                        ) : !enabled && (
                            <div className="agent-onboarding">
                                <h3>{label('onboardingTitle')}</h3>
                                <p>{label('onboardingCopy')}</p>
                                <button type="button" className="agent-send" onClick={() => setView('settings')}>
                                    <Settings size={15} />{label('openSettings')}
                                </button>
                                <p className="agent-onboarding-footnote">{label('offline')}</p>
                            </div>
                        )}

                        <div className="agent-controls-card">
                            {status?.providers && (
                                <label className="agent-scope">
                                    <span>{label('provider')}</span>
                                    <select value={activeProvider} disabled={switchLocked} onChange={event => choose(event.target.value)}>
                                        <option value="gemini">Google Gemini</option>
                                        <option value="openai">OpenAI</option>
                                    </select>
                                </label>
                            )}
                            <label className="agent-scope">
                                <span>{label('topic')}</span>
                                <select value={scope} onChange={event => setScope(event.target.value)}>
                                    <option value="auto">{label('auto')} · {label(buildAgentContext({ ...workbench, language }).stage)}</option>
                                    {stages.map(stage => <option key={stage} value={stage}>{label(stage)}</option>)}
                                </select>
                            </label>
                        </div>

                        {context.plan.status === 'stale' && <p className="agent-notice" role="status">{label('stale')}</p>}

                        <button className="agent-prompt" type="button" onClick={() => { setText(label('prompt_' + context.stage)); input.current?.focus(); }}>
                            <span className="agent-prompt-tag">{label('usePrompt')}</span>
                            <span>{label('prompt_' + context.stage)}</span>
                        </button>

                        {conversation.turns.length === 0 && (
                            <div className="agent-quick-prompts">
                                <span className="agent-quick-title">{t('agent_quick_prompts_title')}</span>
                                <div className="agent-quick-list">
                                    {['agent_quick_1', 'agent_quick_2', 'agent_quick_3'].map(key => (
                                        <button
                                            key={key}
                                            type="button"
                                            className="agent-quick-chip"
                                            onClick={() => { setText(t(key)); input.current?.focus(); }}
                                        >
                                            {t(key)}
                                        </button>
                                    ))}
                                </div>
                            </div>
                        )}

                        <div className="agent-history" aria-label={label('history')}>
                            {conversation.turns.map(turn => {
                                const stale = turn.hash && (context.plan.status !== 'current' || context.plan.decision_hash !== turn.hash || turn.planStatus === 'stale');
                                return (
                                    <article className="agent-turn" key={turn.id}>
                                        <small className="agent-turn-meta">{label('turn')} {turn.id.slice(0, 8)} · {turn.stage && label(turn.stage)} {turn.hash && '· ' + turn.hash.slice(0, 8)}</small>
                                        {turn.question && <p className="agent-question">{turn.question}</p>}
                                        {stale && <p className="agent-notice">{label('old')}</p>}
                                        <div className="agent-reply">
                                            {Object.values(turn.parts).sort((a, b) => a.output_index - b.output_index || a.content_index - b.content_index)
                                                .map(part => <p className="agent-text" key={part.part_id}>{part.text}</p>)}
                                            {Object.values(turn.cards).map(card => <AgentToolCard key={card.tool_id} card={card} />)}
                                        </div>
                                        <small className={`agent-turn-status is-${turn.status}`} role="status">{label(turn.status)}{turn.error && ' · ' + turn.error}</small>
                                    </article>
                                );
                            })}
                        </div>

                        {conversation.error && (
                            <p className="agent-notice is-danger" role="alert">
                                {label(['PROVIDER_MISMATCH', 'TURN_ACTIVE', 'ORIGIN_FORBIDDEN', 'UPSTREAM_AUTH', 'AGENT_UNAVAILABLE'].includes(conversation.error)
                                    ? conversation.error : conversation.error === 'INVALID_STREAM' ? 'invalid' : conversation.error === 'BODY_TOO_LARGE' ? 'size' : 'error')} · {conversation.error}
                            </p>
                        )}
                        {conversation.deletePending && !conversation.busy && !conversation.lost && <p className="agent-notice" role="status">{label('retryDelete')}</p>}
                        {activeProvider === 'gemini' && conversation.ids.pending && !conversation.busy && <p className="agent-notice">{label('googleUnconfirmed')}</p>}
                        {conversation.lost ? (
                            <div className="agent-notice">
                                <p>{label('lost')}</p>
                                <button type="button" onClick={conversation.reset}>{label('fresh')}</button>
                            </div>
                        ) : conversation.ids.pending && !conversation.busy && (
                            <div className="agent-notice">
                                <p>{label('restored')}</p>
                                <button type="button" onClick={conversation.recover}>{label('recover')}</button>
                            </div>
                        )}
                    </div>

                    <form className="agent-compose" onSubmit={submit}>
                        <textarea ref={input} value={text} onChange={event => setText(event.target.value)}
                            onKeyDown={handleTextareaKeyDown}
                            rows={2} aria-label={label('input')} placeholder={label('input')} />
                        <div className="agent-actions">
                            <button type="button" className="agent-ghost-btn"
                                disabled={!conversation.ids.session || Boolean(conversation.ids.pending) || conversation.busy}
                                onClick={conversation.clear}>
                                <Trash2 size={14} /><span>{label('clear')}</span>
                            </button>
                            <span className="agent-compose-hint">{label('sendHint')}</span>
                            {conversation.ids.pending && (
                                <button type="button" className="agent-ghost-btn" disabled={conversation.stopping && conversation.busy}
                                    onClick={conversation.stop}>
                                    <Square size={14} /><span>{label(conversation.stopping ? 'cancelling' : 'stop')}</span>
                                </button>
                            )}
                            <button type="submit" className="agent-send" disabled={!canSend}>
                                <Send size={15} /><span>{label('send')}</span>
                            </button>
                        </div>
                        <details className="agent-disclosure">
                            <summary>{label('retentionShort')} · {label('retentionDetail')}</summary>
                            <p>{label(activeProvider === 'gemini' ? 'geminiRetention' : 'retention')}</p>
                        </details>
                    </form>
                </>}
            </section>
        </div>}
    </>;
}
