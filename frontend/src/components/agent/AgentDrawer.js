import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, ChevronRight, FileText, Maximize2, Minimize2, Radar, Settings, Sparkles, Square, Trash2, X } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import { buildAgentContext, stages } from './AgentContextBuilder';
import { agentRequest, savedProvider, saveProvider } from './agentTransport';
import useAgentConversation from './useAgentConversation';
import AgentToolCard, { AgentToolSteps } from './AgentToolCard';
import AgentSettingsPanel from './AgentSettingsPanel';
import AgentBriefRenderer from './AgentBriefRenderer';
import { buildCioBriefRequest, deriveProactiveSignals } from './proactiveSignals';
import { runViewTransition } from '../../utils/viewTransition';
import '../../styles/agent.css';

const KNOWN_ERROR_LABELS = new Set([
    'PROVIDER_MISMATCH', 'TURN_ACTIVE', 'ORIGIN_FORBIDDEN', 'UPSTREAM_AUTH',
    'AGENT_UNAVAILABLE', 'UPSTREAM_ERROR', 'UPSTREAM_TIMEOUT', 'UPSTREAM_LIMIT',
    'TOOL_LIMIT', 'RESULT_TOO_LARGE'
]);

const WIDE_STORAGE_KEY = 'quantCompass.agent.wide';

function storedWideMode() {
    try { return localStorage.getItem(WIDE_STORAGE_KEY) === 'true'; } catch { return false; }
}

export default function AgentDrawer({
    workbench,
    pendingTrigger = null,
    onTriggerConsumed,
    onBriefStateChange
}) {
    const { language, t } = useLanguage();
    const [open, setOpen] = useState(false);
    const [view, setView] = useState('chat');
    const [wide, setWide] = useState(storedWideMode);
    const [status, setStatus] = useState(null);
    const [attempt, setAttempt] = useState(0);
    const [scope, setScope] = useState('auto');
    const [text, setText] = useState('');
    const [deferredTrigger, setDeferredTrigger] = useState(null);
    const trigger = useRef(null), dialog = useRef(null), closeButton = useRef(null), input = useRef(null), bodyRef = useRef(null), prevTurnsLen = useRef(0), openRef = useRef(open);
    openRef.current = open;
    const openai = useAgentConversation('openai'), gemini = useAgentConversation('gemini');
    const reconcileOpenai = openai.reconcileSession, reconcileGemini = gemini.reconcileSession;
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

    const baseContext = useMemo(() => buildAgentContext({ ...workbench, language }), [workbench, language]);
    const context = useMemo(
        () => (scope === 'auto' ? baseContext : { ...baseContext, stage: scope }),
        [baseContext, scope]
    );
    const { signals } = deriveProactiveSignals(workbench, t);
    const label = key => t('agent_' + key);
    const openDrawer = useCallback(() => {
        runViewTransition({
            scope: 'drawer',
            type: openRef.current ? 'none' : 'drawer-open',
            update: () => setOpen(true)
        });
    }, []);
    const close = useCallback(() => {
        runViewTransition({
            scope: 'drawer',
            type: 'drawer-close',
            update: () => {
                setDeferredTrigger(null);
                setOpen(false);
            },
            onAfterDomUpdate: () => {
                trigger.current?.focus();
            }
        });
    }, []);

    const toggleWide = () => {
        setWide(prev => {
            const next = !prev;
            try { localStorage.setItem(WIDE_STORAGE_KEY, String(next)); } catch { /* Ignore storage error */ }
            return next;
        });
    };

    useEffect(() => {
        if (onBriefStateChange) {
            onBriefStateChange(conversation.latestBriefHash);
        }
    }, [conversation.latestBriefHash, onBriefStateChange]);

    useEffect(() => {
        const count = conversation.turns.length;
        const addedTurn = count > prevTurnsLen.current;
        prevTurnsLen.current = count;
        if (!open || view !== 'chat' || !bodyRef.current || count === 0) return;
        const el = bodyRef.current;
        const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 140;
        if (addedTurn || nearBottom) {
            el.scrollTop = el.scrollHeight;
        }
    }, [open, view, conversation.turns]);

    useEffect(() => {
        if (!pendingTrigger) return;
        onTriggerConsumed?.();
        runViewTransition({
            scope: 'drawer',
            type: openRef.current ? 'none' : 'drawer-open',
            update: () => {
                setDeferredTrigger(pendingTrigger);
                setOpen(true);
                setView('chat');
                if (pendingTrigger.scope && stages.includes(pendingTrigger.scope)) {
                    setScope(pendingTrigger.scope);
                }
            }
        });
    }, [pendingTrigger, onTriggerConsumed]);

    useEffect(() => {
        if (!open) return undefined;
        closeButton.current?.focus();
        const controller = new AbortController();
        setStatus(null);
        agentRequest('/status', 'GET', undefined, controller.signal)
            .then(async response => {
                const liveHeader = response.headers?.get?.('x-agent-live-providers');
                const result = await response.json();
                return { result, liveHeader };
            })
            .then(({ result, liveHeader }) => {
                if (controller.signal.aborted) return;
                if (typeof liveHeader === 'string') {
                    const live = new Set(liveHeader.split(',').map(item => item.trim()).filter(Boolean));
                    reconcileOpenai(live.has('openai'));
                    reconcileGemini(live.has('gemini'));
                }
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
                .filter(element => element.tagName === 'SUMMARY'
                    ? !element.closest('details')?.parentElement?.closest('details:not([open])')
                    : !element.closest('details:not([open])'));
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
    }, [open, attempt, close, reconcileOpenai, reconcileGemini]);

    const enabled = Boolean(status?.enabled && config?.configured && activeProvider);
    const readyToSend = enabled && !conversation.busy && !conversation.deletePending && !conversation.ids.pending && !conversation.lost;
    const canSend = readyToSend && text.trim() && [...text.trim()].length <= 4000;

    const dispatchAction = useCallback((action) => {
        if (!action?.prompt) return;
        const scoped = action.scope && stages.includes(action.scope)
            ? { ...baseContext, stage: action.scope }
            : context;
        if (action.reuseIfPresent && action.kind === 'cio_brief'
            && conversation.latestBriefHash
            && conversation.latestBriefHash === scoped.plan.decision_hash) {
            return;
        }
        if (!readyToSend) {
            setDeferredTrigger(action);
            return;
        }
        saveProvider(activeProvider);
        conversation.send(action.prompt, scoped, true, {
            kind: action.kind || 'insight',
            displayLabel: action.displayLabel || action.ctaLabel || action.label || null
        });
    }, [activeProvider, baseContext, context, conversation, readyToSend]);

    useEffect(() => {
        if (!deferredTrigger || !open || !status || status.error) return;
        if (deferredTrigger.kind === 'cio_brief' && baseContext.plan.status !== 'current') {
            setDeferredTrigger(null);
            return;
        }
        if (deferredTrigger.reuseIfPresent && deferredTrigger.kind === 'cio_brief'
            && conversation.latestBriefHash
            && conversation.latestBriefHash === baseContext.plan.decision_hash) {
            setDeferredTrigger(null);
            return;
        }
        if (!readyToSend) return;
        const action = deferredTrigger;
        setDeferredTrigger(null);
        dispatchAction(action);
    }, [deferredTrigger, open, status, readyToSend, baseContext.plan.status, baseContext.plan.decision_hash, conversation.latestBriefHash, dispatchAction]);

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
        if (deferredTrigger && updatedStatus?.providers?.[chosen]?.configured) {
            setView('chat');
        }
    }

    const canRunCioBrief = baseContext.plan.status === 'current';
    const hasCurrentBrief = Boolean(canRunCioBrief && conversation.latestBriefHash === baseContext.plan.decision_hash);
    const radarSignals = signals.filter(item => item.id !== 'plan_ready').slice(0, 3);
    const hasTurns = conversation.turns.length > 0;

    return <>
        <button type="button" className="agent-fab" ref={trigger} aria-label={label('open')}
            aria-controls="workbench-agent" aria-expanded={open} onClick={openDrawer}>
            <Sparkles size={17} aria-hidden="true" />
            <span>{label('open')}</span>
            {signals.length > 0 && (
                <span className="agent-fab-dot" aria-hidden="true">{signals.length}</span>
            )}
        </button>
        {open && <div className="agent-overlay" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
            <section className={`agent-drawer ${wide ? 'is-wide' : ''}`} id="workbench-agent" role="dialog" aria-modal="true"
                aria-labelledby="agent-title" ref={dialog}>
                <header className="agent-head">
                    <div className="agent-head-brand">
                        <span className="agent-head-mark" aria-hidden="true"><Sparkles size={16} /></span>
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
                    <div key="settings" className="agent-body agent-panel-stage">
                        <AgentSettingsPanel
                            status={status?.error ? null : status}
                            initialProvider={activeProvider}
                            switchLocked={switchLocked}
                            onSaved={handleSettingsSaved}
                        />
                    </div>
                ) : <div key="chat" className="agent-panel-stage agent-chat-shell">
                    <div className="agent-context-bar">
                        {status?.providers && (
                            <label className="agent-context-pill">
                                <span>{label('provider')}</span>
                                <select value={activeProvider} disabled={switchLocked} onChange={event => choose(event.target.value)}>
                                    <option value="gemini">Google Gemini</option>
                                    <option value="openai">OpenAI / Compatible</option>
                                </select>
                            </label>
                        )}
                        <label className="agent-context-pill">
                            <span>{label('topic')}</span>
                            <select value={scope} onChange={event => setScope(event.target.value)}>
                                <option value="auto">{label('auto')} · {label(baseContext.stage)}</option>
                                {stages.map(stage => <option key={stage} value={stage}>{label(stage)}</option>)}
                            </select>
                        </label>
                    </div>

                    <div className="agent-body" ref={bodyRef}>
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
                                {deferredTrigger && (
                                    <p className="agent-pending-intent">
                                        {label('pendingIntentHint').replace('{action}', deferredTrigger.displayLabel || label('cio_brief_btn'))}
                                    </p>
                                )}
                                <p>{label('onboardingCopy')}</p>
                                <button type="button" className="agent-send" onClick={() => setView('settings')}>
                                    <Settings size={15} />{label('openSettings')}
                                </button>
                                <p className="agent-onboarding-footnote">{label('offline')}</p>
                            </div>
                        )}

                        {context.plan.status === 'stale' && <p className="agent-notice" role="status">{label('stale')}</p>}

                        {!hasTurns && (
                            <div className="agent-welcome">
                                {canRunCioBrief && (
                                    <div className="agent-cio-box">
                                        <div className="agent-cio-copy">
                                            <strong><FileText size={14} aria-hidden="true" />{label('cio_brief_heading')}</strong>
                                            <span>{label('cio_brief_short_desc')}</span>
                                        </div>
                                        <button
                                            type="button"
                                            className="agent-send agent-cio-trigger"
                                            disabled={!readyToSend}
                                            onClick={() => dispatchAction({ ...buildCioBriefRequest(t), reuseIfPresent: false })}
                                        >
                                            <Sparkles size={14} aria-hidden="true" />
                                            <span>{label(hasCurrentBrief ? 'cio_brief_regen_btn' : 'cio_brief_btn')}</span>
                                        </button>
                                    </div>
                                )}

                                {radarSignals.length > 0 && (
                                    <div className="agent-radar-panel" aria-label={label('radar_section_title')}>
                                        <span className="agent-quick-title">
                                            <Radar size={13} aria-hidden="true" />
                                            {label('radar_drawer_title')}
                                        </span>
                                        <div className="agent-radar-chips">
                                            {radarSignals.map(signal => (
                                                <button
                                                    key={signal.id}
                                                    type="button"
                                                    className={`agent-radar-chip is-${signal.severity}`}
                                                    disabled={!readyToSend}
                                                    onClick={() => dispatchAction(signal)}
                                                >
                                                    <strong>{signal.title}</strong>
                                                    <span>{signal.ctaLabel}</span>
                                                </button>
                                            ))}
                                        </div>
                                    </div>
                                )}

                                <button className="agent-prompt" type="button" onClick={() => { setText(label('prompt_' + context.stage)); input.current?.focus(); }}>
                                    <span className="agent-prompt-tag">{label('usePrompt')}</span>
                                    <span>{label('prompt_' + context.stage)}</span>
                                </button>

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
                            </div>
                        )}

                        <div className="agent-history" aria-label={label('history')}>
                            {conversation.turns.map(turn => {
                                const stale = turn.hash && (context.plan.status !== 'current' || context.plan.decision_hash !== turn.hash || turn.planStatus === 'stale');
                                const headingText = turn.displayLabel || turn.question;
                                const allCards = Object.values(turn.cards);
                                const simCards = allCards.filter(card => card.status === 'ok' && card.tool === 'simulate_what_if');
                                const stepCards = allCards.filter(card => !(card.status === 'ok' && card.tool === 'simulate_what_if'));
                                const hasReplyParts = Object.keys(turn.parts).length > 0;
                                return (
                                    <article className={`agent-turn${turn.kind === 'cio_brief' ? ' is-brief' : ''}`} key={turn.id}>
                                        {headingText && (
                                            <div className="agent-msg-user">
                                                <p className="agent-question">{headingText}</p>
                                            </div>
                                        )}
                                        <div className="agent-msg-assistant">
                                            <span className="agent-avatar" aria-hidden="true"><Sparkles size={13} /></span>
                                            <div className="agent-reply">
                                                {stale && <p className="agent-notice">{label('old')}</p>}
                                                <AgentToolSteps cards={stepCards} turnStatus={turn.status} />
                                                {turn.status === 'running' && !hasReplyParts && stepCards.length === 0 && (
                                                    <p className="agent-thinking">{label('thinking')}</p>
                                                )}
                                                <AgentBriefRenderer
                                                    turn={turn}
                                                    workbench={workbench}
                                                    canFollowUp={readyToSend}
                                                    onFollowUp={dispatchAction}
                                                />
                                                {simCards.map(card => <AgentToolCard key={card.tool_id} card={card} />)}
                                                {turn.error && (
                                                    <p className="agent-turn-error" role="alert">
                                                        {label(KNOWN_ERROR_LABELS.has(turn.error) ? turn.error : 'error')}
                                                        {turn.errorMessage && ` (${turn.errorMessage})`}
                                                    </p>
                                                )}
                                                <small className={`agent-turn-status is-${turn.status}`} role="status">{label(turn.status)}{turn.error && ' · ' + turn.error}</small>
                                            </div>
                                        </div>
                                    </article>
                                );
                            })}
                        </div>

                        {hasTurns && (canRunCioBrief || radarSignals.length > 0) && (
                            <details className="agent-shortcuts-bar">
                                <summary className="agent-shortcuts-summary">
                                    <ChevronRight size={13} className="agent-steps-chevron" aria-hidden="true" />
                                    <Sparkles size={13} aria-hidden="true" />
                                    <span>{label('shortcutsToggle')}</span>
                                </summary>
                                <div className="agent-shortcuts-body">
                                    {canRunCioBrief && (
                                        <button
                                            type="button"
                                            className="agent-quick-chip"
                                            disabled={!readyToSend}
                                            onClick={() => dispatchAction({ ...buildCioBriefRequest(t), reuseIfPresent: false })}
                                        >
                                            <FileText size={13} aria-hidden="true" />
                                            <span>{label(hasCurrentBrief ? 'cio_brief_regen_btn' : 'cio_brief_btn')}</span>
                                        </button>
                                    )}
                                    {radarSignals.map(signal => (
                                        <button
                                            key={signal.id}
                                            type="button"
                                            className="agent-quick-chip"
                                            disabled={!readyToSend}
                                            onClick={() => dispatchAction(signal)}
                                        >
                                            <Radar size={13} aria-hidden="true" />
                                            <span>{signal.title} · {signal.ctaLabel}</span>
                                        </button>
                                    ))}
                                </div>
                            </details>
                        )}

                        {conversation.error && (
                            <p className="agent-notice is-danger" role="alert">
                                {label(KNOWN_ERROR_LABELS.has(conversation.error)
                                    ? conversation.error : conversation.error === 'INVALID_STREAM' ? 'invalid' : conversation.error === 'BODY_TOO_LARGE' ? 'size' : 'error')} · {conversation.error}
                                {conversation.errorDetail && ` (${conversation.errorDetail})`}
                            </p>
                        )}
                        {conversation.deletePending && !conversation.busy && !conversation.lost && <p className="agent-notice" role="status">{label('retryDelete')}</p>}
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
                        <div className="agent-composer-box">
                            <textarea ref={input} value={text} onChange={event => setText(event.target.value)}
                                onKeyDown={handleTextareaKeyDown}
                                rows={2} aria-label={label('input')} placeholder={label('input')} />
                            <div className="agent-actions">
                                <button type="button" className="agent-ghost-btn"
                                    disabled={(!conversation.ids.session && !hasTurns) || Boolean(conversation.ids.pending) || conversation.busy}
                                    onClick={conversation.clear}>
                                    <Trash2 size={14} /><span>{label('clear')}</span>
                                </button>
                                <span className="agent-compose-hint">{label('sendHint')}</span>
                                {conversation.ids.pending && (
                                    <button type="button" className="agent-stop-btn" disabled={conversation.stopping && conversation.busy}
                                        onClick={conversation.stop}>
                                        <Square size={12} /><span>{label(conversation.stopping ? 'cancelling' : 'stop')}</span>
                                    </button>
                                )}
                                <button type="submit" className="agent-send-circle" aria-label={label('send')} title={label('send')} disabled={!canSend}>
                                    <ArrowUp size={16} aria-hidden="true" />
                                </button>
                            </div>
                        </div>
                        <details className="agent-disclosure">
                            <summary>{label('retentionShort')} · {label('retentionDetail')}</summary>
                            <p>{label('localRuntimeRetention')}</p>
                        </details>
                    </form>
                </div>}
            </section>
        </div>}
    </>;
}
