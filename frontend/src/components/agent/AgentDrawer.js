import React, { useCallback, useEffect, useRef, useState } from 'react';
import { MessageSquare, X, Send, Square, Trash2 } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import { buildAgentContext, stages } from './AgentContextBuilder';
import { agentRequest, savedProvider, saveProvider } from './agentTransport';
import useAgentConversation from './useAgentConversation';
import AgentToolCard from './AgentToolCard';
import '../../styles/agent.css';

export default function AgentDrawer({workbench}) {
    const {language, t} = useLanguage();
    const [open, setOpen] = useState(false);
    const [status, setStatus] = useState(null);
    const [attempt, setAttempt] = useState(0);
    const [consent, setConsent] = useState(false);
    const [scope, setScope] = useState('auto');
    const [text, setText] = useState('');
    const trigger = useRef(null), dialog = useRef(null), closeButton = useRef(null), input = useRef(null);
    const openai = useAgentConversation('openai'), gemini = useAgentConversation('gemini');
    const [provider, setSelection] = useState(() => {
        if (gemini.ids.pending) return 'gemini';
        if (openai.ids.pending) return 'openai';
        const stored = savedProvider();
        return ['openai', 'gemini'].includes(stored) ? stored : null;
    });
    const conversation = provider === 'gemini' ? gemini : openai;
    const config = status?.providers?.[provider] || (provider === 'openai' ? status : null);
    const switchLocked = [openai, gemini].some(slot => slot.busy || slot.ids.pending || slot.deletePending);
    function choose(next) {
        if (!next || next === provider || switchLocked) return;
        setConsent(false); setText(''); setSelection(next); saveProvider(next);
    }
    const context = buildAgentContext({...workbench, language});
    if (scope !== 'auto') context.stage = scope;
    const label = key => t('agent_' + key);
    const close = useCallback(() => { setOpen(false); trigger.current?.focus(); }, []);

    useEffect(() => {
        if (!open) return undefined;
        closeButton.current?.focus();
        const controller = new AbortController();
        setStatus(null);
        agentRequest('/status', 'GET', undefined, controller.signal).then(response => response.json())
            .then(result => {
                if (!controller.signal.aborted) {
                    setStatus(result);
                    setSelection(previous => previous || (result.providers ? result.default_provider : 'openai'));
                }
            })
            .catch(() => { if (!controller.signal.aborted) setStatus({error: true}); });
        function keyboard(event) {
            if (event.key === 'Escape') { event.preventDefault(); close(); return; }
            if (event.key !== 'Tab') return;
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

    const enabled = Boolean(status?.enabled && config?.configured && provider);
    const canSend = enabled && consent && text.trim() && [...text.trim()].length <= 4000
        && !conversation.busy && !conversation.deletePending && !conversation.ids.pending && !conversation.lost;
    function submit(event) {
        event.preventDefault();
        if (!canSend) return;
        input.current?.focus();
        saveProvider(provider);
        conversation.send(text, context, consent);
        setText('');
    }
    return <>
        <button type="button" className="agent-fab" ref={trigger} aria-label={label('open')}
            aria-controls="workbench-agent" aria-expanded={open} onClick={() => setOpen(true)}>
            <MessageSquare size={19} aria-hidden="true"/><span>{label('open')}</span>
        </button>
        {open && <div className="agent-overlay" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
            <section className="agent-drawer" id="workbench-agent" role="dialog" aria-modal="true"
                aria-labelledby="agent-title" ref={dialog}>
                <header className="agent-head"><div><MessageSquare size={20} aria-hidden="true"/><h2 id="agent-title">{label('title')}</h2></div>
                    <button ref={closeButton} type="button" aria-label={label('close')} onClick={close}><X size={21}/></button></header>
                <div className="agent-body">
                    {status?.error ? <p role="alert">{label('statusError')} <button onClick={() => setAttempt(n => n + 1)}>{label('retry')}</button></p>
                        : !status ? <p role="status">{label('loading')}</p> : !enabled && <p className="agent-notice">{label('offline')}</p>}
                    {status?.providers && <label className="agent-scope">{label('provider')}
                        <select value={provider || ''} disabled={switchLocked} onChange={event => choose(event.target.value)}>
                            {!provider && <option value="">{label('chooseProvider')}</option>}
                            <option value="openai">OpenAI</option><option value="gemini">Google Gemini</option>
                        </select></label>}
                    {config?.model && <p>{label('model')} · {config.model}</p>}
                    <label className="agent-scope">{label('topic')}<select value={scope} onChange={event => setScope(event.target.value)}>
                        <option value="auto">{label('auto')} · {label(buildAgentContext({...workbench, language}).stage)}</option>
                        {stages.map(stage => <option key={stage} value={stage}>{label(stage)}</option>)}</select></label>
                    {context.plan.status === 'stale' && <p className="agent-notice" role="status">{label('stale')}</p>}
                    <button className="agent-prompt" type="button" onClick={() => { setText(label('prompt_' + context.stage)); input.current?.focus(); }}>
                        {label('prompt_' + context.stage)}</button>
                    <div className="agent-history" aria-label={label('history')}>
                    {provider && conversation.turns.map(turn => {
                        const stale = turn.hash && (context.plan.status !== 'current' || context.plan.decision_hash !== turn.hash || turn.planStatus === 'stale');
                        return <article className="agent-turn" key={turn.id}>
                            <small>{label('turn')} {turn.id.slice(0, 8)} · {turn.stage && label(turn.stage)} {turn.hash && '· ' + turn.hash.slice(0, 8)}</small>
                            {turn.question && <p className="agent-question">{turn.question}</p>}
                            {stale && <p className="agent-notice">{label('old')}</p>}
                            {Object.values(turn.parts).sort((a,b) => a.output_index-b.output_index || a.content_index-b.content_index)
                                .map(part => <p className="agent-text" key={part.part_id}>{part.text}</p>)}
                            {Object.values(turn.cards).map(card => <AgentToolCard key={card.tool_id} card={card}/>)}
                            <small role="status">{label(turn.status)}{turn.error && ' · ' + turn.error}</small>
                        </article>;
                    })}</div>
                    {conversation.error && <p role="alert">{label(['PROVIDER_MISMATCH','TURN_ACTIVE','ORIGIN_FORBIDDEN','UPSTREAM_AUTH','AGENT_UNAVAILABLE'].includes(conversation.error)
                        ? conversation.error : conversation.error === 'INVALID_STREAM' ? 'invalid' : conversation.error === 'BODY_TOO_LARGE' ? 'size' : 'error')} · {conversation.error}</p>}
                    {conversation.deletePending && !conversation.busy && !conversation.lost && <p role="status">{label('retryDelete')}</p>}
                    {provider === 'gemini' && conversation.ids.pending && !conversation.busy && <p>{label('googleUnconfirmed')}</p>}
                    {conversation.lost ? <p className="agent-notice">{label('lost')} <button onClick={conversation.reset}>{label('fresh')}</button></p>
                        : conversation.ids.pending && !conversation.busy && <p className="agent-notice">{label('restored')} <button onClick={conversation.recover}>{label('recover')}</button></p>}
                </div>
                <form className="agent-compose" onSubmit={submit}>
                    <p>{provider && label(provider === 'gemini' ? 'geminiRetention' : 'retention')}</p>
                    <label className="agent-consent"><input type="checkbox" disabled={!enabled} checked={consent} onChange={event => setConsent(event.target.checked)}/>{label(provider === 'gemini' ? 'geminiConsent' : 'consent')}</label>
                    <textarea ref={input} value={text} onChange={event => setText(event.target.value)}
                        rows={2} aria-label={label('input')} placeholder={label('input')}/>
                    <div className="agent-actions">
                        <button type="button" disabled={!conversation.ids.session || Boolean(conversation.ids.pending) || conversation.busy}
                            onClick={conversation.clear}><Trash2 size={15}/>{label('clear')}</button>
                        {conversation.ids.pending && <button type="button" disabled={conversation.stopping && conversation.busy}
                            onClick={conversation.stop}><Square size={14}/>{label(conversation.stopping ? 'cancelling' : 'stop')}</button>}
                        <button type="submit" className="agent-send" disabled={!canSend}><Send size={16}/>{label('send')}</button>
                    </div>
                </form>
            </section>
        </div>}
    </>;
}
