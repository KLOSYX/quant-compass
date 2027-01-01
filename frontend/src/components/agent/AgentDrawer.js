import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    ArrowUp, ChevronRight, FileText, Maximize2, Minimize2, Radar,
    Settings, Sparkles, Square, Trash2, X
} from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import { buildAgentContext, stages } from './AgentContextBuilder';
import { agentRequest } from './agentTransport';
import useAgentConversation from './useAgentConversation';
import { AgentToolSteps } from './AgentToolCard';
import AgentSettingsPanel, {
    CodexMark,
    CodexModelPicker,
    CodexTurnFooter,
    useCodexLogin,
    useCodexSelection
} from './AgentSettingsPanel';
import AgentBriefRenderer from './AgentBriefRenderer';
import { buildCioBriefRequest, deriveProactiveSignals } from './proactiveSignals';
import { runViewTransition } from '../../utils/viewTransition';
import '../../styles/agent.css';

const KNOWN_ERROR_LABELS = new Set([
    'CAPACITY_EXCEEDED', 'TURN_ACTIVE', 'ORIGIN_FORBIDDEN', 'UPSTREAM_AUTH', 'AGENT_UNAVAILABLE',
    'UPSTREAM_ERROR', 'UPSTREAM_TIMEOUT', 'UPSTREAM_LIMIT', 'TOOL_LIMIT', 'RESULT_TOO_LARGE'
]);
const WIDE_KEY = 'quantCompass.agent.wide';
const CONSENT_KEY = 'quantCompass.agent.codex.consent';

function handleDrawerKey(event, dialogEl, close) {
    if (event.key === 'Escape') {
        const isOpenSelect = event.target.tagName === 'SELECT'
            && window.CSS?.supports?.('selector(:open)')
            && event.target.matches(':open');
        if (event.target.tagName === 'OPTION' || isOpenSelect) return;
        event.preventDefault();
        close();
        return;
    }
    if (event.key !== 'Tab' || !dialogEl) return;
    const selector = 'button:not(:disabled),input:not(:disabled),select,textarea,summary,[tabindex="0"]';
    const focusable = [...dialogEl.querySelectorAll(selector)].filter(el => (
        el.tagName === 'SUMMARY'
            ? !el.closest('details')?.parentElement?.closest('details:not([open])')
            : !el.closest('details:not([open])')
    ));
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (!dialogEl.contains(document.activeElement)) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
        return;
    }
    if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
    }
}

function readStorageFlag(storage, key, expected) {
    try {
        return storage.getItem(key) === expected;
    } catch {
        return false;
    }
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
    const [wide, setWide] = useState(() => readStorageFlag(localStorage, WIDE_KEY, 'true'));
    const [status, setStatus] = useState(null);
    const [attempt, setAttempt] = useState(0);
    const [scope, setScope] = useState('auto');
    const [text, setText] = useState('');
    const [deferredTrigger, setDeferredTrigger] = useState(null);
    const [consent, setConsent] = useState(() => readStorageFlag(sessionStorage, CONSENT_KEY, 'yes'));

    const login = useCodexLogin(status, () => {
        setStatus(null);
        setAttempt(n => n + 1);
        setView('chat');
    });

    const trigger = useRef(null);
    const dialog = useRef(null);
    const closeBtn = useRef(null);
    const input = useRef(null);
    const bodyRef = useRef(null);
    const prevLen = useRef(0);
    const openRef = useRef(open);
    openRef.current = open;

    const selection = useCodexSelection(status);
    const conversation = useAgentConversation('codex', selection.options);
    const reconcile = conversation.reconcileSession;
    const baseContext = useMemo(
        () => buildAgentContext({ ...workbench, language }),
        [workbench, language]
    );
    const context = useMemo(
        () => (scope === 'auto' ? baseContext : { ...baseContext, stage: scope }),
        [baseContext, scope]
    );
    const { signals } = deriveProactiveSignals(workbench, t);
    const label = key => t(`agent_${key}`);

    const authorize = value => {
        setConsent(value);
        try {
            sessionStorage.setItem(CONSENT_KEY, value ? 'yes' : 'no');
        } catch {
            // ignore storage errors
        }
    };

    const openDrawer = useCallback(() => runViewTransition({
        scope: 'drawer',
        type: openRef.current ? 'none' : 'drawer-open',
        update: () => setOpen(true)
    }), []);

    const close = useCallback(() => runViewTransition({
        scope: 'drawer',
        type: 'drawer-close',
        update: () => {
            setDeferredTrigger(null);
            setOpen(false);
        },
        onAfterDomUpdate: () => {
            trigger.current?.focus();
        }
    }), []);

    const toggleWide = () => setWide(prev => {
        const next = !prev;
        try {
            localStorage.setItem(WIDE_KEY, String(next));
        } catch {
            // ignore storage errors
        }
        return next;
    });

    useEffect(() => {
        onBriefStateChange?.(conversation.latestBriefHash);
    }, [conversation.latestBriefHash, onBriefStateChange]);

    useEffect(() => {
        const count = conversation.turns.length;
        const added = count > prevLen.current;
        prevLen.current = count;
        if (!open || view !== 'chat' || !bodyRef.current || !count) return;
        const el = bodyRef.current;
        if (added || el.scrollHeight - el.scrollTop - el.clientHeight < 140) {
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
        closeBtn.current?.focus();
        const controller = new AbortController();
        setStatus(null);
        agentRequest('/status', 'GET', undefined, controller.signal)
            .then(async res => ({
                result: await res.json(),
                liveHeader: res.headers?.get?.('x-agent-live-providers')
            }))
            .then(({ result, liveHeader }) => {
                if (controller.signal.aborted) return;
                if (typeof liveHeader === 'string') {
                    const live = new Set(liveHeader.split(',').map(s => s.trim()).filter(Boolean));
                    reconcile(live.has('codex'));
                }
                if (result.pending_login && result.configured) setView('settings');
                setStatus(result);
            })
            .catch(() => {
                if (!controller.signal.aborted) setStatus({ error: true });
            });
        const onKey = event => handleDrawerKey(event, dialog.current, close);
        document.addEventListener('keydown', onKey);
        return () => {
            controller.abort();
            document.removeEventListener('keydown', onKey);
        };
    }, [open, attempt, close, reconcile]);

    const enabled = Boolean(
        status?.enabled && status?.configured && !login.waiting && login.phase !== 'starting'
    );
    const readyToSend = enabled
        && consent
        && !selection.invalid
        && !conversation.conflict
        && !conversation.busy
        && !conversation.deletePending
        && !conversation.ids.pending
        && !conversation.lost;
    const canSend = readyToSend && text.trim() && [...text.trim()].length <= 4000;

    const dispatchAction = useCallback(action => {
        if (!action?.prompt) return;
        const scoped = action.scope && stages.includes(action.scope)
            ? { ...baseContext, stage: action.scope }
            : context;
        const alreadyHaveBrief = action.reuseIfPresent
            && action.kind === 'cio_brief'
            && conversation.latestBriefHash
            && conversation.latestBriefHash === scoped.plan.decision_hash;
        if (alreadyHaveBrief) return;
        if (!readyToSend) {
            setDeferredTrigger(action);
            return;
        }
        conversation.send(action.prompt, scoped, consent, {
            kind: action.kind || 'insight',
            displayLabel: action.displayLabel || action.ctaLabel || action.label || null
        });
    }, [baseContext, context, conversation, readyToSend, consent]);

    useEffect(() => {
        if (!deferredTrigger || !open || !status || status.error) return;
        const sameBrief = deferredTrigger.reuseIfPresent
            && deferredTrigger.kind === 'cio_brief'
            && conversation.latestBriefHash
            && conversation.latestBriefHash === baseContext.plan.decision_hash;
        if ((deferredTrigger.kind === 'cio_brief' && baseContext.plan.status !== 'current') || sameBrief) {
            setDeferredTrigger(null);
            return;
        }
        if (!readyToSend) return;
        const action = deferredTrigger;
        setDeferredTrigger(null);
        dispatchAction(action);
    }, [
        deferredTrigger, open, status, readyToSend, baseContext.plan.status,
        baseContext.plan.decision_hash, conversation.latestBriefHash, dispatchAction
    ]);

    const submit = event => {
        event?.preventDefault();
        if (!canSend) return;
        input.current?.focus();
        conversation.send(text, context, consent);
        setText('');
    };

    const handleComposerKeyDown = event => {
        if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent?.isComposing || event.keyCode === 229) {
            return;
        }
        event.preventDefault();
        submit();
    };

    const canRunCioBrief = baseContext.plan.status === 'current';
    const hasCurrentBrief = Boolean(
        canRunCioBrief && conversation.latestBriefHash === baseContext.plan.decision_hash
    );
    const radarSignals = signals.filter(item => item.id !== 'plan_ready').slice(0, 3);
    const hasTurns = conversation.turns.length > 0;
    const runCioBrief = () => dispatchAction({ ...buildCioBriefRequest(t), reuseIfPresent: false });
    const convErrorKey = KNOWN_ERROR_LABELS.has(conversation.error)
        ? conversation.error
        : conversation.error === 'INVALID_STREAM'
            ? 'invalid'
            : conversation.error === 'BODY_TOO_LARGE'
                ? 'size'
                : 'error';
    const fillPrompt = value => {
        setText(value);
        input.current?.focus();
    };

    return (
        <>
            <button
                type="button" className="agent-fab" ref={trigger}
                aria-label={label('open')} aria-controls="workbench-agent" aria-expanded={open}
                onClick={openDrawer}
            >
                <CodexMark />
                <span>{label('open')}</span>
                {signals.length > 0 && <span className="agent-fab-dot" aria-hidden="true">{signals.length}</span>}
            </button>

            {open && (
                <div className="agent-overlay" onMouseDown={e => { if (e.target === e.currentTarget) close(); }}>
                    <section
                        className={`agent-drawer ${wide ? 'is-wide' : ''}`}
                        id="workbench-agent" role="dialog" aria-modal="true" aria-labelledby="agent-title"
                        ref={dialog}
                    >
                        <header className="agent-head">
                            <div className="agent-head-brand">
                                <span className="agent-head-mark" aria-hidden="true"><CodexMark /></span>
                                <div className="agent-head-titles">
                                    <h2 id="agent-title">{label('title')}</h2>
                                    <span className={`agent-status-pill ${enabled ? 'is-online' : ''}`}>
                                        {enabled ? 'Codex' : label('unconfiguredBadge')}
                                    </span>
                                </div>
                            </div>
                            <div className="agent-head-tools">
                                <button
                                    type="button"
                                    className={`agent-tool-btn ${view === 'settings' ? 'is-active' : ''}`}
                                    aria-pressed={view === 'settings'}
                                    onClick={() => setView(prev => (prev === 'settings' ? 'chat' : 'settings'))}
                                >
                                    <Settings size={15} />
                                    <span>{label(view === 'settings' ? 'chatTab' : 'settingsTab')}</span>
                                </button>
                                <button
                                    type="button" className="agent-icon-btn"
                                    aria-label={label(wide ? 'standardMode' : 'wideMode')}
                                    title={label(wide ? 'standardMode' : 'wideMode')}
                                    onClick={toggleWide}
                                >
                                    {wide ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
                                </button>
                                <button ref={closeBtn} type="button" className="agent-icon-btn" aria-label={label('close')} onClick={close}>
                                    <X size={18} />
                                </button>
                            </div>
                        </header>

                        {view === 'settings' ? (
                            <div key="settings" className="agent-body agent-panel-stage">
                                <AgentSettingsPanel status={status} login={login} />
                            </div>
                        ) : (
                            <div key="chat" className="agent-panel-stage agent-chat-shell">
                                <div className="agent-context-bar">
                                    <label className="agent-context-pill">
                                        <span>{label('topic')}</span>
                                        <select value={scope} onChange={e => setScope(e.target.value)}>
                                            <option value="auto">{label('auto')} · {label(baseContext.stage)}</option>
                                            {stages.map(stage => <option key={stage} value={stage}>{label(stage)}</option>)}
                                        </select>
                                    </label>
                                    <span className="codex-access" title={label('readOnlyHint')}>{label('readOnly')}</span>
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
                                        <p className="agent-loading wait-indicator" role="status">{label('loading')}</p>
                                    ) : !enabled && (
                                        <AgentSettingsPanel
                                            status={status}
                                            login={login}
                                            pendingIntent={deferredTrigger && (deferredTrigger.displayLabel || label('cio_brief_btn'))}
                                        />
                                    )}

                                    {context.plan.status === 'stale' && <p className="agent-notice" role="status">{label('stale')}</p>}

                                    {!hasTurns && (
                                        <div className="agent-welcome">
                                            {enabled && <h3 className="codex-welcome">{label('codexWelcome')}</h3>}
                                            {canRunCioBrief && (
                                                <div className="agent-cio-box">
                                                    <div className="agent-cio-copy">
                                                        <strong><FileText size={14} aria-hidden="true" />{label('cio_brief_heading')}</strong>
                                                        <span>{label('cio_brief_short_desc')}</span>
                                                    </div>
                                                    <button type="button" className="agent-send agent-cio-trigger" disabled={!readyToSend} onClick={runCioBrief}>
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
                                                        {radarSignals.map(sig => (
                                                            <button
                                                                key={sig.id} type="button"
                                                                className={`agent-radar-chip is-${sig.severity}`}
                                                                disabled={!readyToSend}
                                                                onClick={() => dispatchAction(sig)}
                                                            >
                                                                <strong>{sig.title}</strong>
                                                                <span>{sig.ctaLabel}</span>
                                                            </button>
                                                        ))}
                                                    </div>
                                                </div>
                                            )}
                                            <button className="agent-prompt" type="button" onClick={() => fillPrompt(label(`prompt_${context.stage}`))}>
                                                <span className="agent-prompt-tag">{label('usePrompt')}</span>
                                                <span>{label(`prompt_${context.stage}`)}</span>
                                            </button>
                                            <div className="agent-quick-prompts">
                                                <span className="agent-quick-title">{t('agent_quick_prompts_title')}</span>
                                                <div className="agent-quick-list">
                                                    {['agent_quick_1', 'agent_quick_2', 'agent_quick_3'].map(key => (
                                                        <button key={key} type="button" className="agent-quick-chip" onClick={() => fillPrompt(t(key))}>
                                                            {t(key)}
                                                        </button>
                                                    ))}
                                                </div>
                                            </div>
                                        </div>
                                    )}

                                    <div className="agent-history" aria-label={label('history')}>
                                        {conversation.turns.map(turn => {
                                            const stale = turn.hash && (
                                                context.plan.status !== 'current'
                                                || context.plan.decision_hash !== turn.hash
                                                || turn.planStatus === 'stale'
                                            );
                                            const headingText = turn.displayLabel || turn.question;
                                            const allCards = Object.values(turn.cards);
                                            const hasReplyParts = Object.keys(turn.parts).length > 0;
                                            return (
                                                <article className={`agent-turn${turn.kind === 'cio_brief' ? ' is-brief' : ''}`} key={turn.id}>
                                                    {headingText && <div className="agent-msg-user"><p className="agent-question">{headingText}</p></div>}
                                                    <div className="agent-msg-assistant">
                                                        <span className="agent-avatar" aria-hidden="true"><CodexMark /></span>
                                                        <div className="agent-reply">
                                                            {stale && <p className="agent-notice">{label('old')}</p>}
                                                            <AgentToolSteps cards={allCards} turnStatus={turn.status} />
                                                            {turn.status === 'running' && !hasReplyParts && !allCards.length && (
                                                                <p className="agent-thinking">{label(turn.model ? 'workingCodex' : 'startingCodex')}</p>
                                                            )}
                                                            <AgentBriefRenderer
                                                                turn={turn} workbench={workbench}
                                                                canFollowUp={readyToSend} onFollowUp={dispatchAction}
                                                            />
                                                            {turn.error && (
                                                                <p className="agent-turn-error" role="alert">
                                                                    {label(KNOWN_ERROR_LABELS.has(turn.error) ? turn.error : 'error')}
                                                                    {turn.errorMessage && ` (${turn.errorMessage})`}
                                                                </p>
                                                            )}
                                                            <CodexTurnFooter
                                                                turn={turn} label={label}
                                                                canEdit={!text && !conversation.busy}
                                                                onEdit={() => fillPrompt(turn.question)}
                                                            />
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
                                                    <button type="button" className="agent-quick-chip" disabled={!readyToSend} onClick={runCioBrief}>
                                                        <FileText size={13} aria-hidden="true" />
                                                        <span>{label(hasCurrentBrief ? 'cio_brief_regen_btn' : 'cio_brief_btn')}</span>
                                                    </button>
                                                )}
                                                {radarSignals.map(sig => (
                                                    <button key={sig.id} type="button" className="agent-quick-chip" disabled={!readyToSend} onClick={() => dispatchAction(sig)}>
                                                        <Radar size={13} aria-hidden="true" />
                                                        <span>{sig.title} · {sig.ctaLabel}</span>
                                                    </button>
                                                ))}
                                            </div>
                                        </details>
                                    )}

                                    {conversation.conflict && <p className="agent-notice" role="alert">{label('otherTab')}</p>}
                                    {conversation.error && !conversation.conflict && (
                                        <p className="agent-notice is-danger" role="alert">
                                            {label(convErrorKey)} · {conversation.error}
                                            {conversation.errorDetail && ` (${conversation.errorDetail})`}
                                        </p>
                                    )}
                                    {conversation.deletePending && !conversation.busy && !conversation.lost && (
                                        <p className="agent-notice" role="status">{label('retryDelete')}</p>
                                    )}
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
                                    {enabled && (
                                        <label className="codex-consent">
                                            <input type="checkbox" checked={consent} onChange={e => authorize(e.target.checked)} />
                                            {label(consent ? 'consentShort' : 'consent')}
                                        </label>
                                    )}
                                    <div className="agent-composer-box">
                                        <textarea
                                            ref={input} value={text} rows={2}
                                            onChange={e => setText(e.target.value)}
                                            onKeyDown={handleComposerKeyDown}
                                            aria-label={label('input')} placeholder={label('input')}
                                        />
                                        <div className="agent-actions">
                                            {enabled && status.models && (
                                                <CodexModelPicker
                                                    selection={selection}
                                                    disabled={conversation.busy || Boolean(conversation.ids.pending)}
                                                    onReload={() => setAttempt(n => n + 1)}
                                                />
                                            )}
                                            <button
                                                type="button" className="agent-ghost-btn"
                                                title={label('clear')} aria-label={label('clear')}
                                                aria-busy={conversation.deletePending && conversation.busy}
                                                disabled={(!conversation.ids.session && !hasTurns) || Boolean(conversation.ids.pending) || conversation.busy}
                                                onClick={conversation.clear}
                                            >
                                                <Trash2 size={14} aria-hidden="true" />
                                            </button>
                                            {conversation.ids.pending && (
                                                <button
                                                    type="button" className="agent-stop-btn"
                                                    disabled={conversation.stopping && conversation.busy}
                                                    aria-busy={conversation.stopping && conversation.busy}
                                                    onClick={conversation.stop}
                                                >
                                                    <Square size={12} />
                                                    <span>{label(conversation.stopping ? 'cancelling' : 'stop')}</span>
                                                </button>
                                            )}
                                            <button
                                                type="submit" className="agent-send-circle"
                                                aria-label={label('send')} title={label('sendHint')}
                                                disabled={!canSend}
                                            >
                                                <ArrowUp size={16} aria-hidden="true" />
                                            </button>
                                        </div>
                                    </div>
                                    <details className="agent-disclosure">
                                        <summary>{label('retentionShort')} · {label('retentionDetail')}</summary>
                                        <p>{label('readOnlyHint')} {label('localRuntimeRetention')}</p>
                                    </details>
                                </form>
                            </div>
                        )}
                    </section>
                </div>
            )}
        </>
    );
}
