import { useCallback, useEffect, useRef, useState } from 'react';
import { agentRequest, applyEvent, readEvents, savedConversation, saveConversation } from './agentTransport';

const REJECTED_CODES = new Set([
    'CAPACITY_EXCEEDED', 'INVALID_INPUT', 'BODY_TOO_LARGE', 'BAD_REQUEST', 'AGENT_UNAVAILABLE',
    'CONSENT_REQUIRED', 'ORIGIN_FORBIDDEN', 'TURN_ACTIVE', 'PROVIDER_MISMATCH', 'SESSION_NOT_FOUND', 'TURN_NOT_FOUND'
]);

const blankTurn = (id, question, context, meta = {}) => ({
    id, question, displayLabel: meta.displayLabel || null, kind: meta.kind || 'chat',
    stage: context?.stage, hash: context?.plan?.decision_hash, planStatus: context?.plan?.status,
    parts: {}, cards: {}, status: 'running'
});

export default function useAgentConversation(provider, selection) {
    const [ids, setIds] = useState(() => savedConversation(provider));
    const current = useRef(ids);
    const [turns, setTurns] = useState([]);
    const [busy, setBusy] = useState(false);
    const [stopping, setStopping] = useState(false);
    const [error, setError] = useState('');
    const [errorDetail, setErrorDetail] = useState('');
    const [conflict, setConflict] = useState(null);
    const [lost, setLost] = useState(false);
    const [deletePending, setDeletePending] = useState(false);
    const reader = useRef(null);
    const queuedStop = useRef(null);
    const alive = useRef(true);

    useEffect(() => {
        alive.current = true;
        return () => { alive.current = false; reader.current?.abort(); };
    }, []);

    const remember = useCallback((session, pending) => {
        current.current = { session, pending };
        saveConversation(session, pending, provider);
        if (alive.current) setIds(current.current);
    }, [provider]);

    const reconcileSession = useCallback(isLive => {
        if (isLive || reader.current) return;
        const { session, pending } = current.current;
        if (!session && !pending) return;
        remember(null, null);
        if (pending && alive.current) setLost(true);
    }, [remember]);

    const edit = (id, update) => {
        if (alive.current) setTurns(prev => prev.map(turn => (turn.id === id ? update(turn) : turn)));
    };
    const finish = (id, status) => {
        if (['cancelled', 'completed', 'failed'].includes(status) && current.current.pending === id) {
            remember(current.current.session, null);
            queuedStop.current = null;
            setStopping(false);
        }
    };

    async function stopRequest(session, id) {
        setStopping(true);
        try {
            const result = await (await agentRequest(`/sessions/${session}/cancel`, 'POST', { request_id: id })).json();
            if (result.session_id !== session || result.request_id !== id) throw new Error();
            if (current.current.pending !== id) return;
            edit(id, turn => ({ ...turn, status: result.status }));
            finish(id, result.status);
        } catch (failure) {
            if (current.current.pending !== id) return;
            if (failure.code === 'SESSION_NOT_FOUND' && reader.current) { queuedStop.current = id; return; }
            setError(failure.code || 'UPSTREAM_ERROR');
            setErrorDetail(failure.detail || '');
            setStopping(false);
        }
    }

    function stop() {
        const { session, pending } = current.current;
        if (!pending) return;
        if (session) void stopRequest(session, pending);
        else { queuedStop.current = pending; setStopping(true); }
    }

    async function exchange(payload) {
        if (reader.current) return;
        const id = payload.request_id;
        const controller = new AbortController();
        reader.current = controller;
        setBusy(true); setError(''); setErrorDetail('');
        let receivedDone = false;
        let querying = payload;

        const abortQueued = () => {
            if (queuedStop.current !== id) return false;
            remember(null, null);
            edit(id, turn => ({ ...turn, status: 'cancelled' }));
            queuedStop.current = null;
            setStopping(false);
            return true;
        };

        try {
            let response;
            try { response = await agentRequest('/chat', 'POST', querying, controller.signal); }
            catch (failure) {
                if (!alive.current || controller.signal.aborted) throw failure;
                if (failure.code === 'DUPLICATE_REQUEST' && (failure.session || current.current.session)) {
                    remember(failure.session || current.current.session, id);
                    querying = { mode: 'recover', session_id: current.current.session, request_id: id };
                } else if (querying.mode === 'send' && querying.session_id && failure.code === 'SESSION_NOT_FOUND') {
                    if (abortQueued()) return;
                    remember(null, id);
                    querying = { ...querying, session_id: null };
                } else if (querying.mode === 'send' && failure.code === 'ORIGIN_FORBIDDEN' && /initialize/i.test(failure.detail || '')) {
                    if (abortQueued()) return;
                    try { await agentRequest('/status', 'GET', undefined, controller.signal); } catch { throw failure; }
                    remember(null, id);
                    querying = { ...querying, session_id: null };
                } else {
                    throw failure;
                }
                response = await agentRequest('/chat', 'POST', querying, controller.signal);
            }
            await readEvents(response, id, querying.session_id, (name, event) => {
                if (!alive.current) return;
                if (name === 'session') {
                    remember(event.session_id, id);
                    if (queuedStop.current === id) { queuedStop.current = null; void stopRequest(event.session_id, id); }
                }
                edit(id, turn => applyEvent(turn, name, event));
                if (name === 'done') { receivedDone = true; finish(id, event.status); setStopping(false); }
            }, provider);
        } catch (failure) {
            if (!alive.current || receivedDone) return;
            const code = failure.code || 'STREAM_INTERRUPTED';
            setError(code); setErrorDetail(failure.detail || '');
            if (code === 'SESSION_NOT_FOUND' || (code === 'TURN_NOT_FOUND' && querying.mode === 'recover')) setLost(true);
            if (code === 'TURN_ACTIVE' && !current.current.session && failure.session) setConflict(failure.session);
            const rejected = REJECTED_CODES.has(code);
            edit(id, turn => ({ ...turn, status: rejected ? 'failed' : 'unconfirmed' }));
            if (rejected) finish(id, 'failed');
            setStopping(false);
        } finally {
            reader.current = null;
            if (alive.current) setBusy(false);
        }
    }

    function send(message, context, consent, meta = {}) {
        if (!consent || !message.trim() || reader.current || current.current.pending || deletePending) return;
        const id = crypto.randomUUID();
        const payload = {
            mode: 'send', provider, ...selection, session_id: current.current.session,
            request_id: id, message: message.trim(), workbench_context: context, cloud_consent: true
        };
        remember(payload.session_id, id);
        setTurns(prev => [...prev, blankTurn(id, payload.message, context, meta)]);
        void exchange(payload);
    }

    function recover() {
        const { session, pending } = current.current;
        if (!pending || reader.current) return;
        if (!session) { setLost(true); return; }
        setTurns(prev => prev.some(t => t.id === pending)
            ? prev.map(t => (t.id === pending ? { ...t, status: 'running', error: null, errorMessage: null, errorRetryable: false } : t))
            : [...prev, blankTurn(pending, null, null)]);
        void exchange({ mode: 'recover', session_id: session, request_id: pending });
    }

    function reset() {
        remember(null, null);
        setConflict(null); setTurns([]); setLost(false); setError(''); setErrorDetail('');
        setStopping(false); setDeletePending(false); queuedStop.current = null;
    }

    async function clear() {
        const { session, pending } = current.current;
        if (pending || busy) return;
        const target = session || conflict;
        if (!target) { reset(); return; }
        setBusy(true); setDeletePending(true); setError(''); setErrorDetail('');
        try {
            const result = await (await agentRequest(`/sessions/${target}`, 'DELETE')).json();
            if (result.session_id !== target || result.deleted !== true) throw new Error();
            reset();
        } catch (failure) {
            if (failure.code === 'SESSION_NOT_FOUND') { reset(); return; }
            setError(failure.code || 'UPSTREAM_ERROR');
            setErrorDetail(failure.detail || '');
        } finally { setBusy(false); }
    }

    const latestBriefHash = [...turns].reverse().find(t => t.kind === 'cio_brief' && t.status === 'completed' && t.hash)?.hash || null;
    return { ids, turns, conflict, busy, deletePending, stopping, error, errorDetail, lost, latestBriefHash, send, stop, recover, clear, reset, reconcileSession };
}
