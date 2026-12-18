import React from 'react';
import {act, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {TextDecoder, TextEncoder} from 'util';
import {LanguageProvider} from '../../LanguageContext';
import {agentTranslations} from '../../i18n/agentTranslations';
import {bindRecommendation, buildAgentContext} from './AgentContextBuilder';
import {readEvents, savedConversation, saveConversation} from './agentTransport';
import AgentDrawer from './AgentDrawer';

const request = 'a8c8b03c-279d-4a5c-a011-ccb1dd611114';
const session = '19e0aa79-13f7-4eb5-b330-328ba209f381';
const hash = 'a'.repeat(64);
const workbench = {fundCodes: ['Z'], fundNames: {Z: 'Fund'}, monthlyInvestment: 3000};
const asJson = (value, ok = true) => ({ok, json: async () => value});
const status = () => asJson({enabled: true, configured: true});
const view = props => <LanguageProvider><AgentDrawer workbench={props}/></LanguageProvider>;
const button = name => screen.getByRole('button', {name});
const content = (event, seq, fields) => 'event: ' + event + '\r\ndata: ' + JSON.stringify({
    v: 1, session_id: session, request_id: request, seq, ...fields
}) + '\r\n\r\n';
const first = mode => content('session', 1, {mode, provider: 'codex', stage: 'recommendation', plan_status: 'current', decision_hash: hash});
const text = (seq, op, value) => content('text_delta', seq, {part_id: 'part', output_index: 0, content_index: 0, op, text: value});
const end = (seq, state = 'completed') => content('done', seq, {status: state});

function stream(read) {
    return {ok: true, headers: {get: () => 'text/event-stream; charset=utf-8'},
        body: {getReader: () => ({read, cancel: async () => {}, releaseLock: () => {}})}};
}
function chunks(value) {
    const bytes = new TextEncoder().encode(value);
    let position = 0;
    return stream(async () => position < bytes.length ? {done: false, value: bytes.slice(position, ++position)} : {done: true});
}
async function open(props = workbench) {
    const ui = render(view(props));
    fireEvent.click(button('Workbench assistant'));
    await waitFor(() => expect(screen.queryByText('Connecting')).not.toBeInTheDocument());
    return ui;
}
function submit(message) {
    fireEvent.change(screen.getByRole('textbox'), {target: {value: message}});
    fireEvent.click(button('Send'));
}
beforeEach(() => {
    sessionStorage.clear();
    sessionStorage.setItem('quantCompass.agent.codex.consent', 'yes');
    localStorage.clear();
    localStorage.setItem('appLanguage', 'en');
    global.TextDecoder = TextDecoder;
    vi.stubGlobal('crypto', {randomUUID: () => request});
    global.fetch = vi.fn().mockResolvedValue(status());
});
afterEach(() => { delete global.fetch; });

test('stage-aware prompts work without per-message checkbox; Escape restores focus even offline', async () => {
    global.fetch.mockResolvedValue(asJson({
        enabled: true,
        provider: 'codex', configured: false
    }));
    await open();
    expect(button('Close assistant')).toHaveFocus();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', {name: 'Question context'}), {target: {value: 'frontier'}});
    fireEvent.click(button(/How do these long-term target options/));
    expect(screen.getByRole('textbox').value).toMatch(/How do these long-term target options/);
    expect(button('Send')).toBeDisabled();
    expect(screen.getByText(/not configured/)).toBeVisible();
    expect(button('Sign in with ChatGPT')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(screen.getByRole('textbox'), {key: 'Escape'});
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button('Workbench assistant')).toHaveFocus();
});

test('snapshots bind a successful response to its submission and never send frontier or backtest curves', () => {
    const result = {decision_hash: hash, asset_categories: {Z: 'equity', RiskFree: 'cash_equivalent'}};
    const submission = {inputs: JSON.stringify({fund_codes: ['Z']}), names: {Z: 'Original'}};
    const binding = bindRecommendation(submission, result);
    const props = {...workbench, binding, submittedPlan: submission, planInputs: submission.inputs, isCurrentPlan: true,
        confirmedPoint: {weights: {Z: 1}}, recommendationResult: result, analysisResult: {efficient_frontier: [{secret: 8}]},
        strategyResult: {actual_fixed_target: {final_value: 10, curve: [99999]}}};
    const snapshot = buildAgentContext(props);
    expect(snapshot.plan.status).toBe('current');
    expect(snapshot.plan.meta.assets[0].name).toBe('Original');
    expect(snapshot.stage).toBe('backtest');
    expect(JSON.stringify(snapshot)).not.toMatch(/secret|99999/);
    expect(buildAgentContext({...props, submittedPlan: {...submission}}).plan.status).toBe('stale');
    expect(buildAgentContext({...props, planInputs: 'edited'}).plan.status).toBe('stale');
    expect(buildAgentContext({...workbench, targetPreview: {point: {weights: {Z: 1}}}}).confirmed_target_weights).toBeNull();
});

test('streamed simulation renders server-supplied differences, replaces text safely and retains a failed delete', async () => {
    const projection = value => ({rows: [{code: 'Z', gross_buy: value}], cash: {}, fees: {}, settlement: {}, deviations: {}});
    const card = content('tool_result', 3, {tool: 'simulate_what_if', tool_id: 'card', status: 'ok', error: null, data: {
        kind: 'simulation', as_of: '2026-11-27', assumptions: {monthly_budget_delta: 2000}, baseline: projection(4),
        scenario: projection(5), delta: {rows: [{code: 'Z', gross_buy: 17.35}]}
    }});
    global.fetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(chunks(first('send') + ': heartbeat\r\n\r\n' +
        text(2, 'append', '半') + card + text(4, 'replace', '<b>结果</b>') + end(5)))
        .mockResolvedValueOnce(asJson({error: {code: 'UPSTREAM_ERROR'}}, false))
        .mockResolvedValueOnce(asJson({session_id: session, deleted: true}));
    await open();
    submit('question');
    await screen.findByText('Completed');
    expect(screen.getByText('<b>结果</b>').querySelector('b')).toBeNull();
    expect(screen.queryByText('半')).toBeNull();
    const comparison = screen.getByText(/17\.35/);
    const group = comparison.closest('details.agent-steps-group');
    expect(group).not.toHaveAttribute('open');
    expect(comparison).not.toBeVisible();
    expect(group.compareDocumentPosition(screen.getByText('<b>结果</b>')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText('This turn used an earlier plan')).toBeVisible();
    const payload = JSON.parse(fetch.mock.calls[1][1].body);
    expect(payload.workbench_context.plan.status).toBe('missing');
    expect(payload.cloud_consent).toBe(true);
    expect(Object.keys(sessionStorage).sort()).toEqual(['quantCompass.agent.codex.consent', 'quantCompass.agent.codex.session']);
    fireEvent.click(button('Clear conversation'));
    expect(await screen.findByRole('alert')).toHaveTextContent('UPSTREAM_ERROR');
    expect(screen.getByText('<b>结果</b>')).toBeInTheDocument();
    fireEvent.click(button('Clear conversation'));
    await waitFor(() => expect(Object.keys(sessionStorage)).toEqual(['quantCompass.agent.codex.consent']));
    expect(fetch.mock.calls[3][0]).toBe('/api/agent/sessions/' + session);
    expect(fetch.mock.calls[3][1].method).toBe('DELETE');
});

test('stop targets the pending request and waits for confirmed cancellation', async () => {
    let release, started = false;
    const reader = stream(async () => {
        if (!started) { started = true; return {done: false, value: new TextEncoder().encode(first('send'))}; }
        return new Promise(resolve => { release = () => resolve({done: false, value: new TextEncoder().encode(end(2, 'cancelled'))}); });
    });
    global.fetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(reader)
        .mockResolvedValueOnce(asJson({session_id: session, request_id: request, status: 'cancelling'}));
    await open(); submit('stop me');
    await waitFor(() => expect(sessionStorage.getItem('quantCompass.agent.codex.session')).toBe(session));
    fireEvent.click(button('Stop'));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({request_id: request});
    expect(fetch.mock.calls[2][0]).toBe('/api/agent/sessions/' + session + '/cancel');
    expect(button('Clear conversation')).toBeDisabled();
    await act(async () => release());
    expect(await screen.findByText('Cancelled')).toBeVisible();
    expect(sessionStorage.getItem('quantCompass.agent.codex.pending')).toBeNull();
});

test('refresh recovers original request without sending a new message; invalid versions are rejected', async () => {
    saveConversation(session, request);
    global.fetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(chunks(first('recover') + text(2, 'replace', 'saved') + end(3)));
    await open();
    fireEvent.click(button('Recover turn'));
    expect(await screen.findByText('saved')).toBeVisible();
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({mode: 'recover', session_id: session, request_id: request});
    await expect(readEvents(chunks(first('send').replace('"v":1','"v":2')), request, null, vi.fn())).rejects.toMatchObject({code: 'INVALID_STREAM'});
});

test('Chinese and English labels have the same keys and substitutions', () => {
    const {zh, en} = agentTranslations;
    expect(Object.keys(zh).sort()).toEqual(Object.keys(en).sort());
    for (const key of Object.keys(en)) {
        expect(zh[key]).toMatch(/\S/);
        expect((en[key].match(/\{[^}]+\}/g) || []).sort()).toEqual((zh[key].match(/\{[^}]+\}/g) || []).sort());
    }
});

test('Codex requires consent and ignores legacy provider pointers', async () => {
    sessionStorage.clear();
    sessionStorage.setItem('quantCompass.agent.old.session', session);
    await open();
    expect(screen.queryByLabelText('Cloud provider')).toBeNull();
    fireEvent.change(screen.getByRole('textbox'), {target: {value: 'hello'}});
    expect(button('Send')).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(button('Send')).toBeEnabled();
    expect(savedConversation().session).toBeNull();
    await expect(readEvents(chunks(content('session', 1, {mode:'send',provider:'gemini',stage:'assets',plan_status:'missing',decision_hash:null}) + end(2)), request, null, vi.fn())).rejects.toThrow();
});

test('a queued stop for a rejected request cannot cancel its successor', async () => {
    const next = 'f0a57bf6-0c3d-4fc9-a664-aa9c6e891061';
    global.crypto.randomUUID = vi.fn().mockReturnValueOnce(request).mockReturnValueOnce(next);
    let rejectFirst;
    const pendingFirst = new Promise(resolve => { rejectFirst = () => resolve(asJson({error: {code: 'AGENT_UNAVAILABLE'}}, false)); });
    fetch.mockResolvedValueOnce(status()).mockReturnValueOnce(pendingFirst)
        .mockResolvedValueOnce(chunks((first('send') + end(2)).replaceAll(request, next)));
    await open();
    submit('first');
    fireEvent.click(button('Stop'));
    await act(async () => rejectFirst());
    expect(await screen.findByText('Failed')).toBeVisible();
    fireEvent.change(screen.getByRole('textbox'), {target: {value: 'second'}});
    fireEvent.click(button('Send'));
    expect(await screen.findByText('Completed')).toBeVisible();
    expect(fetch.mock.calls.map(([path]) => path)).toEqual(['/api/agent/status', '/api/agent/chat', '/api/agent/chat']);
    expect(screen.getByRole('textbox')).toHaveFocus();
    fireEvent.keyDown(document.body, {key: 'Escape'});
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button('Workbench assistant')).toHaveFocus();
});

test('SSE turn error surfaces localized guidance and sanitized detail instead of bare UPSTREAM_ERROR', async () => {
    const sseError = content('error', 2, {
        code: 'UPSTREAM_ERROR',
        message: 'The configured model or endpoint was not found (HTTP 404). <b>Check model</b>',
        retryable: false
    });
    global.fetch
        .mockResolvedValueOnce(status())
        .mockResolvedValueOnce(chunks(first('send') + sseError + end(3, 'failed')));
    await open();
    submit('Generate CIO brief');
    expect(await screen.findByText(/Failed · UPSTREAM_ERROR/)).toBeVisible();
    const detail = screen.getByText(/HTTP 404/);
    expect(detail).toBeVisible();
    expect(detail.querySelector('b')).toBeNull();
    fireEvent.click(button('Edit and retry'));
    expect(screen.getByRole('textbox')).toHaveValue('Generate CIO brief');
    expect(fetch).toHaveBeenCalledTimes(2);
});

test('recovers seamlessly when a stale session_id from before a restart triggers SESSION_NOT_FOUND on send', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000001';
    const codexStatus = asJson({
        enabled: true,
        provider: 'codex', configured: true
    });
    saveConversation(staleSession, null, 'codex');
    global.fetch
        .mockResolvedValueOnce(codexStatus)
        .mockResolvedValueOnce(asJson({error: {code: 'SESSION_NOT_FOUND', message: 'This workspace session is unavailable.', retryable: false}}, false))
        .mockResolvedValueOnce(chunks(
            first('send').replace('"mode":"send"', '"mode":"send","provider":"codex"')
            + text(2, 'replace', 'Each fund plays a clear role.')
            + end(3)
        ));

    await open();
    submit('用白话解释一下我基金池里这些基金分别起什么作用?');

    expect(await screen.findByText('Each fund plays a clear role.')).toBeVisible();
    expect(screen.getByText('Completed')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText(/Turn status is unconfirmed/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', {name: 'Start a new local conversation'})).not.toBeInTheDocument();

    const firstChatBody = JSON.parse(fetch.mock.calls[1][1].body);
    const retryChatBody = JSON.parse(fetch.mock.calls[2][1].body);
    expect(firstChatBody.session_id).toBe(staleSession);
    expect(retryChatBody.session_id).toBeNull();
    expect(retryChatBody.provider).toBe('codex');
    expect(retryChatBody.message).toBe('用白话解释一下我基金池里这些基金分别起什么作用?');
    expect(savedConversation('codex')).toEqual({session, pending: null});
});

test('status header reconciles stale sessionStorage before sending so first question after restart never 404s', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000002';
    const statusWithLiveHeader = {
        ok: true,
        headers: {get: name => name.toLowerCase() === 'x-agent-live-providers' ? '' : null},
        json: async () => ({
            enabled: true,
            provider: 'codex', configured: true
        })
    };
    saveConversation(staleSession, null, 'codex');
    global.fetch
        .mockResolvedValueOnce(statusWithLiveHeader)
        .mockResolvedValueOnce(chunks(
            first('send').replace('"mode":"send"', '"mode":"send","provider":"codex"')
            + text(2, 'replace', 'Fresh session reply')
            + end(3)
        ));

    await open();
    expect(savedConversation('codex')).toEqual({session: null, pending: null});
    expect(button('Clear conversation')).toBeDisabled();

    submit('Fresh question');
    expect(await screen.findByText('Fresh session reply')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(fetch.mock.calls[1][1].body).session_id).toBeNull();
    expect(savedConversation('codex')).toEqual({session, pending: null});
});

test('re-initializes owner cookie and rotates session when backend restarts while drawer is open', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000003';
    const codexStatus = asJson({
        enabled: true,
        provider: 'codex', configured: true
    });
    saveConversation(staleSession, null, 'codex');
    global.fetch
        .mockResolvedValueOnce(codexStatus)
        .mockResolvedValueOnce(asJson({error: {code: 'ORIGIN_FORBIDDEN', message: 'Initialize the local workbench session first.'}}, false))
        .mockResolvedValueOnce(codexStatus)
        .mockResolvedValueOnce(chunks(
            first('send').replace('"mode":"send"', '"mode":"send","provider":"codex"')
            + text(2, 'replace', 'Recovered after cookie refresh')
            + end(3)
        ));

    await open();
    submit('Question after restart');
    expect(await screen.findByText('Recovered after cookie refresh')).toBeVisible();
    expect(fetch.mock.calls.map(([path]) => path)).toEqual([
        '/api/agent/status',
        '/api/agent/chat',
        '/api/agent/status',
        '/api/agent/chat'
    ]);
    expect(JSON.parse(fetch.mock.calls[3][1].body).session_id).toBeNull();
});

test('recover hitting SESSION_NOT_FOUND marks turn failed instead of unconfirmed and clears stuck pending', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000004';
    saveConversation(staleSession, request, 'codex');
    global.fetch
        .mockResolvedValueOnce(status())
        .mockResolvedValueOnce(asJson({error: {code: 'SESSION_NOT_FOUND', message: 'This workspace session is unavailable.', retryable: false}}, false));

    await open();
    fireEvent.click(button('Recover turn'));

    expect(await screen.findByText('Failed')).toBeVisible();
    expect(screen.queryByText(/Turn status is unconfirmed/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', {name: 'Start a new local conversation'})).toBeVisible();
    expect(savedConversation('codex').pending).toBeNull();
});

test('clear on an already-gone backend session resets cleanly without trapping the user', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000005';
    saveConversation(staleSession, null, 'codex');
    global.fetch
        .mockResolvedValueOnce(status())
        .mockResolvedValueOnce(asJson({error: {code: 'SESSION_NOT_FOUND', message: 'This workspace session is unavailable.'}}, false));

    await open();
    fireEvent.click(button('Clear conversation'));

    await waitFor(() => expect(savedConversation('codex')).toEqual({session: null, pending: null}));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', {name: 'Start a new local conversation'})).not.toBeInTheDocument();
});

test('Codex metadata, copy use the actual turn', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText}});
    try {
        global.fetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(chunks(first('send') +
            content('codex', 2, {model: 'fixture-model', effort: 'high', tokens: 537}) +
            text(3, 'append', 'First answer') + end(4)));
        await open();
        submit('First question');
        expect(await screen.findByText('fixture-model · high')).toBeVisible();
        expect(screen.getByText('537 tokens')).toBeVisible();
        fireEvent.click(button('Copy reply'));
        expect(await screen.findByText('Copied')).toBeVisible();
        expect(writeText).toHaveBeenCalledWith('First answer');
    } finally {
        delete navigator.clipboard;
    }
});

test('orphan session requires explicit clearing and cannot silently inherit another tab', async () => {
    global.fetch.mockResolvedValueOnce(status())
        .mockResolvedValueOnce(asJson({error: {code: 'TURN_ACTIVE'}, session_id: session}, false))
        .mockResolvedValueOnce(asJson({session_id: session, deleted: true}));
    await open();
    submit('new tab');
    expect(await screen.findByText('Failed')).toBeVisible();
    expect(savedConversation()).toEqual({session:null, pending:null});
    fireEvent.click(button('Clear conversation'));
    await waitFor(() => expect(fetch.mock.calls[2][0]).toBe('/api/agent/sessions/' + session));
    expect(fetch.mock.calls[2][1].method).toBe('DELETE');
});

test('capacity rejection never leaves a phantom pending turn', async () => {
    global.fetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(asJson({error: {code:'CAPACITY_EXCEEDED'}}, false));
    await open();
    submit('question');
    expect(await screen.findByText('Failed')).toBeVisible();
    expect(savedConversation().pending).toBeNull();
});

const offlineCodex = () => asJson({enabled:true, configured:false, provider:'codex'});
const waitingLogin = {id:session, state:'waiting', auth_url:'https://auth.openai.com/oauth/authorize?state=example'};

test('browser sign-in opens only OpenAI and refreshes status without sending chat', async () => {
    sessionStorage.clear();
    const popup = {location:{replace:vi.fn()},close:vi.fn()};
    const launch = vi.spyOn(window,'open').mockReturnValue(popup);
    try {
        global.fetch.mockResolvedValueOnce(offlineCodex()).mockResolvedValueOnce(asJson(waitingLogin))
            .mockResolvedValueOnce(asJson({id:session, state:'completed', auth_url:null})).mockResolvedValueOnce(status());
        await open();
        const loginButton = button('Sign in with ChatGPT');
        fireEvent.click(loginButton);
        expect(loginButton).toHaveAttribute('aria-busy', 'true');
        expect(await screen.findByRole('checkbox')).not.toBeChecked();
        expect(popup.location.replace).toHaveBeenCalledWith(waitingLogin.auth_url);
        expect(fetch.mock.calls.map(([path]) => path)).toEqual(['/api/agent/status','/api/agent/login','/api/agent/login/'+session,'/api/agent/status']);
        expect(fetch.mock.calls[1][1].body).toBe('{}');
    } finally { launch.mockRestore(); }
});

test('blocked popup offers a safe link, cancellation and retry', async () => {
    const launch = vi.spyOn(window,'open').mockReturnValue(null);
    try {
        global.fetch.mockResolvedValueOnce(offlineCodex()).mockResolvedValueOnce(asJson(waitingLogin))
            .mockImplementation(async (path, {method}) => {
                if (path !== '/api/agent/login/' + session) throw new Error(path);
                if (method === 'GET') return asJson(waitingLogin);
                if (method === 'DELETE') return asJson({id:session,state:'cancelled',auth_url:null});
                throw new Error(method);
            });
        await open();
        fireEvent.click(button('Sign in with ChatGPT'));
        expect(await screen.findByRole('link',{name:'Open sign-in page'})).toHaveAttribute('href',waitingLogin.auth_url);
        await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/agent/login/' + session, expect.objectContaining({method:'GET'})));
        await act(async () => { fireEvent.click(button('Cancel sign-in')); });
        expect(await screen.findByText('Sign-in cancelled.')).toBeVisible();
        expect(fetch.mock.calls.filter(([, options]) => options.method === 'DELETE')).toHaveLength(1);
        expect(button('Sign in with ChatGPT')).toBeEnabled();
    } finally { launch.mockRestore(); }
});

test('resumes login after refresh without starting a second flow', async () => {
    global.fetch.mockResolvedValueOnce(asJson({enabled:true,configured:false,pending_login:session}))
        .mockResolvedValueOnce(asJson({id:session,state:'expired',auth_url:null}));
    await open();
    expect(await screen.findByText(/Sign-in expired/)).toBeVisible();
    expect(fetch.mock.calls[1][1].method).toBe('GET');
});

test('switching panels keeps login progress and never launches a second flow', async () => {
    const launch = vi.spyOn(window, 'open').mockReturnValue(null);
    try {
        global.fetch.mockResolvedValueOnce(offlineCodex()).mockResolvedValueOnce(asJson(waitingLogin))
            .mockResolvedValue(asJson(waitingLogin));
        await open();
        fireEvent.click(button('Sign in with ChatGPT'));
        await screen.findByRole('button', {name:'Cancel sign-in'});
        fireEvent.click(button('Settings'));
        expect(button('Cancel sign-in')).toBeEnabled();
        fireEvent.click(button('Chat'));
        expect(button('Cancel sign-in')).toBeEnabled();
        expect(fetch.mock.calls.filter(([, options]) => options.method === 'POST')).toHaveLength(1);
    } finally { launch.mockRestore(); }
});

const modelStatus = () => asJson({enabled:true, configured:true, models:[
    {model:'a',label:'Alpha',efforts:['medium','high'],default_effort:'high',is_default:true},
    {model:'b',label:'Beta',efforts:['low','medium'],default_effort:'low',is_default:false}
]});

test('Codex model choices follow the catalog and persist for the next question', async () => {
    global.fetch.mockResolvedValueOnce(modelStatus()).mockResolvedValueOnce(modelStatus())
        .mockResolvedValueOnce(chunks(first('send') + text(2,'append','done') + end(3)));
    const ui = await open();
    const model = () => screen.getByRole('combobox', {name:'Model'});
    const effort = () => screen.getByRole('combobox', {name:'Reasoning effort'});
    expect(model()).toHaveValue('a');
    expect(effort()).toHaveValue('high');
    fireEvent.change(model(), {target:{value:'b'}});
    expect(effort()).toHaveValue('low');
    expect(screen.queryByRole('option', {name:'High'})).toBeNull();
    fireEvent.change(effort(), {target:{value:'medium'}});
    ui.unmount();
    await open();
    expect(model()).toHaveValue('b');
    expect(effort()).toHaveValue('medium');
    submit('test');
    expect(model()).toBeDisabled();
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toMatchObject({model:'b',effort:'medium'});
    await screen.findByText('Completed');
});

test('removed model blocks silent fallback until the user resets selection', async () => {
    localStorage.setItem('quantCompass.agent.codex.selection',JSON.stringify({model:'gone',effort:'high'}));
    global.fetch.mockResolvedValueOnce(modelStatus());
    await open();
    fireEvent.change(screen.getByRole('textbox'), {target:{value:'test'}});
    expect(button('Send')).toBeDisabled();
    fireEvent.click(button('Reset selection'));
    expect(button('Send')).toBeEnabled();
});

test('catalog failure can be retried without discarding model preference', async () => {
    localStorage.setItem('quantCompass.agent.codex.selection',JSON.stringify({model:'b',effort:'medium'}));
    global.fetch.mockResolvedValueOnce(asJson({enabled:true,configured:true,models:[]})).mockResolvedValueOnce(modelStatus());
    await open();
    fireEvent.change(screen.getByRole('textbox'), {target:{value:'test'}});
    expect(button('Send')).toBeDisabled();
    fireEvent.click(button('Retry'));
    expect(await screen.findByRole('combobox', {name:'Model'})).toHaveValue('b');
    expect(screen.getByRole('combobox', {name:'Reasoning effort'})).toHaveValue('medium');
    expect(button('Send')).toBeEnabled();
});

test.each(['cancelled','failed'])('unfinished simulation stops spinning when the turn is %s', async state => {
    global.fetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(chunks(first('send') +
        content('tool_start', 2, {tool:'simulate_what_if', tool_id:'unfinished'}) + end(3,state)));
    await open();
    submit('simulate');
    await screen.findByText(state === 'cancelled' ? 'Cancelled' : 'Failed');
    const group = document.querySelector('.agent-steps-group');
    expect(group).toHaveTextContent('Interrupted');
    expect(group.querySelector('.agent-spin')).toBeNull();
    expect(group).not.toHaveAttribute('open');
});
