import { useEffect, useRef, useState } from 'react';
import { agentRequest, applyEvent, readEvents, savedConversation, saveConversation } from './agentTransport';

const blankTurn = (id, question, context) => ({id, question, stage: context?.stage, hash: context?.plan?.decision_hash,
    planStatus: context?.plan?.status, parts: {}, cards: {}, status: 'running'});

export default function useAgentConversation() {
    const [ids, setIds] = useState(savedConversation);
    const current = useRef(ids);
    const [turns, setTurns] = useState([]);
    const [busy, setBusy] = useState(false);
    const [stopping, setStopping] = useState(false);
    const [error, setError] = useState('');
    const [lost, setLost] = useState(false);
    const reader = useRef(null);
    const queuedStop = useRef(null);
    const initial = useRef(null);
    const alive = useRef(true);

    useEffect(() => {
        alive.current = true;
        return () => { alive.current = false; reader.current?.abort(); };
    }, []);

    function remember(session, pending) {
        current.current = {session, pending};
        saveConversation(session, pending);
        if (alive.current) setIds(current.current);
    }
    function edit(id, update) {
        if (alive.current) setTurns(previous => previous.map(turn => turn.id === id ? update(turn) : turn));
    }
    function finish(id, status) {
        if (['cancelled', 'completed', 'failed'].includes(status) && current.current.pending === id) {
            remember(current.current.session, null);
            initial.current = null;
            queuedStop.current = null;
            setStopping(false);
        }
    }
    async function stopRequest(session, id) {
        setStopping(true);
        try {
            const response = await agentRequest('/sessions/' + session + '/cancel', 'POST', {request_id: id});
            const result = await response.json();
            if (result.session_id !== session || result.request_id !== id) throw new Error();
            if (current.current.pending !== id) return;
            edit(id, turn => ({...turn, status: result.status}));
            finish(id, result.status);
        } catch (failure) {
            if (current.current.pending !== id) return;
            setError(failure.code || 'UPSTREAM_ERROR');
            setStopping(false);
        }
    }
    function stop() {
        const {session, pending} = current.current;
        if (!pending) return;
        if (session) void stopRequest(session, pending);
        else { queuedStop.current = pending; setStopping(true); }
    }

    async function exchange(payload) {
        if (reader.current) return;
        const id = payload.request_id;
        const controller = new AbortController();
        reader.current = controller;
        setBusy(true); setError('');
        let receivedDone = false;
        let querying = payload;
        try {
            let response;
            try { response = await agentRequest('/chat', 'POST', querying, controller.signal); }
            catch (failure) {
                if (failure.code !== 'DUPLICATE_REQUEST' || !(failure.session || current.current.session)) throw failure;
                remember(failure.session || current.current.session, id);
                querying = {mode: 'recover', session_id: current.current.session, request_id: id};
                response = await agentRequest('/chat', 'POST', querying, controller.signal);
            }
            await readEvents(response, id, querying.session_id, (name, event) => {
                if (!alive.current) return;
                if (name === 'session') {
                    remember(event.session_id, id);
                    initial.current = null;
                    if (queuedStop.current === id) {
                        queuedStop.current = null;
                        void stopRequest(event.session_id, id);
                    }
                }
                edit(id, turn => applyEvent(turn, name, event));
                if (name === 'done') {
                    receivedDone = true;
                    finish(id, event.status);
                    setStopping(false);
                }
            });
        } catch (failure) {
            if (!alive.current || receivedDone) return;
            const code = failure.code || 'STREAM_INTERRUPTED';
            setError(code);
            if (code === 'SESSION_NOT_FOUND' || (code === 'TURN_NOT_FOUND' && querying.mode === 'recover')) setLost(true);
            const rejected = ['INVALID_INPUT','BODY_TOO_LARGE','BAD_REQUEST','AGENT_UNAVAILABLE','CONSENT_REQUIRED','ORIGIN_FORBIDDEN','TURN_ACTIVE'].includes(code);
            edit(id, turn => ({...turn, status: rejected ? 'failed' : 'unconfirmed'}));
            if (rejected) finish(id, 'failed');
            setStopping(false);
        } finally {
            reader.current = null;
            if (alive.current) setBusy(false);
        }
    }

    function send(message, context, consent) {
        if (!consent || !message.trim() || reader.current || current.current.pending) return;
        const id = crypto.randomUUID();
        const payload = {mode: 'send', session_id: current.current.session, request_id: id,
            message: message.trim(), workbench_context: context, cloud_consent: true};
        remember(payload.session_id, id);
        initial.current = payload;
        setTurns(previous => [...previous, blankTurn(id, payload.message, context)]);
        void exchange(payload);
    }

    function recover() {
        const {session, pending} = current.current;
        if (!pending || reader.current) return;
        if (!session && !initial.current) { setLost(true); return; }
        setTurns(previous => previous.some(turn => turn.id === pending)
            ? previous.map(turn => turn.id === pending ? {...turn, status: 'running', error: null} : turn)
            : [...previous, blankTurn(pending, null, null)]);
        void exchange(session ? {mode: 'recover', session_id: session, request_id: pending} : initial.current);
    }
    function reset() {
        remember(null, null);
        setTurns([]); setLost(false); setError(''); setStopping(false);
        initial.current = null; queuedStop.current = null;
    }
    async function clear() {
        const {session, pending} = current.current;
        if (pending || busy || !session) return;
        setBusy(true); setError('');
        try {
            const response = await agentRequest('/sessions/' + session, 'DELETE');
            const result = await response.json();
            if (result.session_id !== session || result.deleted !== true) throw new Error();
            reset();
        } catch (failure) {
            setError(failure.code || 'UPSTREAM_ERROR');
            if (failure.code === 'SESSION_NOT_FOUND') setLost(true);
        } finally { setBusy(false); }
    }
    return {ids, turns, busy, stopping, error, lost, send, stop, recover, clear, reset};
}
