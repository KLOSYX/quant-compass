const endpoint = '/api/agent';
const prefix = 'quantCompass.agent.';
const slotKey = (provider, field) => prefix + provider + '.' + field;

export function savedProvider() {
    try { return sessionStorage.getItem(prefix + 'provider'); } catch { return null; }
}
export function saveProvider(provider) {
    try { sessionStorage.setItem(prefix + 'provider', provider); } catch { /* Private tab. */ }
}
export function savedConversation(provider = 'openai') {
    try {
        const fields = ['session', 'pending'];
        const ids = Object.fromEntries(fields.map(field => [field, sessionStorage.getItem(slotKey(provider, field))]));
        if (provider === 'openai') {
            const legacy = Object.fromEntries(fields.map(field => [field, sessionStorage.getItem(prefix + field)]));
            // A pending request always belongs to the session it was stored with.
            if (!(ids.session || ids.pending) || (ids.session && ids.session === legacy.session)) {
                for (const field of fields) {
                    if (!ids[field] && legacy[field]) {
                        sessionStorage.setItem(slotKey(provider, field), legacy[field]);
                        ids[field] = legacy[field];
                    }
                }
            }
            if (ids.session || ids.pending) fields.forEach(field => sessionStorage.removeItem(prefix + field));
        }
        return ids;
    } catch { return {session: null, pending: null}; }
}
export function saveConversation(session, pending, provider = 'openai') {
    for (const [field, value] of [['session', session], ['pending', pending]]) {
        try {
            if (value) sessionStorage.setItem(slotKey(provider, field), value);
            else sessionStorage.removeItem(slotKey(provider, field));
        } catch { /* A storage-restricted tab can still use the in-memory session. */ }
    }
}

export async function agentRequest(path, method, body, signal) {
    const payload = body === undefined ? undefined : JSON.stringify(body);
    if (payload && new Blob([payload]).size > 65536) throw Object.assign(new Error(), {code: 'BODY_TOO_LARGE'});
    const response = await fetch(endpoint + path, {method, credentials: 'same-origin', signal,
        ...(payload ? {body: payload, headers: {'Content-Type': 'application/json'}} : {})});
    if (!response.ok) {
        const details = await response.json().catch(() => ({}));
        throw Object.assign(new Error(), {
            code: details.error?.code || 'UPSTREAM_ERROR',
            detail: typeof details.error?.message === 'string' && details.error.message.trim() ? details.error.message.trim() : '',
            session: details.session_id
        });
    }
    return response;
}

const protocolError = () => Object.assign(new Error(), {code: 'INVALID_STREAM'});
const validUUID = value => typeof value === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const keyedRows = rows => Array.isArray(rows) && rows.every(row => object(row) && typeof row.code === 'string');
function validCard(data) {
    if (!['ok', 'unavailable', 'error'].includes(data.status)) return false;
    if (data.status !== 'ok') return data.data === null && typeof data.error?.code === 'string';
    if (data.error !== null || !object(data.data)) return false;
    if (data.tool !== 'simulate_what_if') return true;
    const {kind, baseline, scenario, delta, as_of} = data.data;
    return kind === 'simulation' && typeof as_of === 'string' && object(delta) && keyedRows(delta.rows)
        && [baseline, scenario].every(plan => object(plan) && keyedRows(plan.rows)
            && ['cash', 'fees', 'settlement', 'deviations'].every(key => object(plan[key])));
}
const knownTools = new Set(['get_workbench_snapshot', 'explain_plan_reconciliation', 'simulate_what_if', 'inspect_asset', 'get_decision_history', 'get_portfolio_diagnostics', 'run_python_analysis']);
export async function readEvents(response, requestId, sessionId, receive, provider = 'openai') {
    if (!response.headers.get('content-type')?.includes('text/event-stream') || !response.body) throw protocolError();
    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8', {fatal: true});
    let buffer = '', sequence = 0, session = sessionId, done = false;
    const process = block => {
        const lines = block.split(/\r?\n/).filter(line => line && !line.startsWith(':'));
        if (!lines.length) return;
        const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim();
        const dataLines = lines.filter(line => line.startsWith('data:'));
        if (dataLines.length !== 1) throw protocolError();
        let data;
        try { data = JSON.parse(dataLines[0].slice(5)); } catch { throw protocolError(); }
        if (data?.v !== 1 || data.seq !== sequence + 1 || data.request_id !== requestId || !validUUID(data.session_id)
            || (session && data.session_id !== session) || (!sequence && event !== 'session') || done) throw protocolError();
        session = data.session_id;
        sequence = data.seq;
        if (event === 'session' && ((data.provider === undefined ? 'openai' : data.provider) !== provider || sequence !== 1 || !['send','recover'].includes(data.mode)
            || !['assets','frontier','holdings_budget','recommendation','backtest'].includes(data.stage)
            || !['current','stale','missing'].includes(data.plan_status)
            || (data.decision_hash !== null && !/^[a-f0-9]{64}$/.test(data.decision_hash)))) throw protocolError();
        if (event === 'text_delta' && (!['append', 'replace'].includes(data.op) || typeof data.text !== 'string'
            || typeof data.part_id !== 'string' || !data.part_id || data.output_index < 0 || data.content_index < 0 || !Number.isInteger(data.output_index) || !Number.isInteger(data.content_index))) throw protocolError();
        if ((event === 'tool_start' || event === 'tool_result') && (!knownTools.has(data.tool) || typeof data.tool_id !== 'string' || !data.tool_id)) throw protocolError();
        if ((event === 'tool_result' && !validCard(data)) || (event === 'error' && typeof data.code !== 'string')) throw protocolError();
        if (event === 'done') {
            if (!['completed', 'cancelled', 'failed', 'unconfirmed'].includes(data.status)) throw protocolError();
            done = true;
        }
        if (!['session', 'text_delta', 'tool_start', 'tool_result', 'error', 'done'].includes(event)) throw protocolError();
        receive(event, data);
    };
    try {
        while (!done) {
            const chunk = await reader.read();
            buffer += decoder.decode(chunk.value, {stream: !chunk.done});
            let boundary;
            while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
                process(buffer.slice(0, boundary.index));
                buffer = buffer.slice(boundary.index + boundary[0].length);
            }
            if (chunk.done) break;
        }
        if (!done) throw Object.assign(new Error(), {code: 'STREAM_INTERRUPTED'});
    } finally {
        try { await reader.cancel(); } finally { reader.releaseLock(); }
    }
}

export function applyEvent(turn, event, data) {
    if (event === 'session') return {...turn, hash: data.decision_hash, stage: data.stage, planStatus: data.plan_status};
    if (event === 'text_delta') {
        const parts = {...turn.parts};
        parts[data.part_id] = {...data, text: (data.op === 'append' ? parts[data.part_id]?.text || '' : '') + data.text};
        return {...turn, parts};
    }
    if (event === 'tool_start' || event === 'tool_result') return {...turn, cards: {...turn.cards, [data.tool_id]: data}};
    if (event === 'error') {
        return {
            ...turn,
            error: data.code,
            errorMessage: typeof data.message === 'string' && data.message.trim() ? data.message.trim() : null,
            errorRetryable: Boolean(data.retryable)
        };
    }
    if (event === 'done') return {...turn, status: data.status};
    return turn;
}
