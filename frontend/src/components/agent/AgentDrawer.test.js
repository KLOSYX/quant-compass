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
const first = mode => content('session', 1, {mode, stage: 'recommendation', plan_status: 'current', decision_hash: hash});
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
    localStorage.clear();
    localStorage.setItem('appLanguage', 'en');
    global.TextDecoder = TextDecoder;
    global.crypto = {randomUUID: () => request};
    global.fetch = jest.fn().mockResolvedValue(status());
});
afterEach(() => { delete global.fetch; });

test('stage-aware prompts work without per-message checkbox; Escape restores focus even offline', async () => {
    global.fetch.mockResolvedValue(asJson({
        enabled: true,
        default_provider: null,
        providers: {
            gemini: {configured: false, model: null, default_model: 'gemini-2.5-flash', key_source: 'none'},
            openai: {configured: false, model: null, default_model: 'gpt-4.1-mini', key_source: 'none'}
        }
    }));
    await open();
    expect(button('Close assistant')).toHaveFocus();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', {name: 'Question context'}), {target: {value: 'frontier'}});
    fireEvent.click(button(/How do these long-term target options/));
    expect(screen.getByRole('textbox').value).toMatch(/How do these long-term target options/);
    expect(button('Send')).toBeDisabled();
    expect(screen.getByText(/not configured/)).toBeVisible();
    expect(button('Configure API')).toBeVisible();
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
    expect(screen.getByText(/17\.35/)).toBeInTheDocument();
    expect(screen.getByText('This turn used an earlier plan')).toBeVisible();
    const payload = JSON.parse(fetch.mock.calls[1][1].body);
    expect(payload.workbench_context.plan.status).toBe('missing');
    expect(payload.cloud_consent).toBe(true);
    expect(Object.keys(sessionStorage).sort()).toEqual(['quantCompass.agent.openai.session', 'quantCompass.agent.provider']);
    fireEvent.click(button('Clear conversation'));
    expect(await screen.findByRole('alert')).toHaveTextContent('UPSTREAM_ERROR');
    expect(screen.getByText('<b>结果</b>')).toBeInTheDocument();
    fireEvent.click(button('Clear conversation'));
    await waitFor(() => expect(Object.keys(sessionStorage)).toEqual(['quantCompass.agent.provider']));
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
    await waitFor(() => expect(sessionStorage.getItem('quantCompass.agent.openai.session')).toBe(session));
    fireEvent.click(button('Stop'));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({request_id: request});
    expect(fetch.mock.calls[2][0]).toBe('/api/agent/sessions/' + session + '/cancel');
    expect(button('Clear conversation')).toBeDisabled();
    await act(async () => release());
    expect(await screen.findByText('Cancelled')).toBeVisible();
    expect(sessionStorage.getItem('quantCompass.agent.openai.pending')).toBeNull();
});

test('refresh recovers original request without sending a new message; invalid versions are rejected', async () => {
    saveConversation(session, request);
    global.fetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(chunks(first('recover') + text(2, 'replace', 'saved') + end(3)));
    await open();
    fireEvent.click(button('Recover turn'));
    expect(await screen.findByText('saved')).toBeVisible();
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({mode: 'recover', session_id: session, request_id: request});
    await expect(readEvents(chunks(first('send').replace('"v":1','"v":2')), request, null, jest.fn())).rejects.toMatchObject({code: 'INVALID_STREAM'});
});

test('Chinese and English labels have the same keys and substitutions', () => {
    const {zh, en} = agentTranslations;
    expect(Object.keys(zh).sort()).toEqual(Object.keys(en).sort());
    for (const key of Object.keys(en)) {
        expect(zh[key]).toMatch(/\S/);
        expect((en[key].match(/\{[^}]+\}/g) || []).sort()).toEqual((zh[key].match(/\{[^}]+\}/g) || []).sort());
    }
});

test('provider switch clears draft, isolates history, and validates the SSE recipient', async () => {
    const both = asJson({enabled: true, default_provider: 'gemini', providers: {
        openai: {configured: true, model: 'oa'}, gemini: {configured: true, model: 'gm'}
    }});
    global.fetch.mockResolvedValueOnce(both).mockResolvedValueOnce(chunks(
        first('send').replace('"mode":"send"', '"mode":"send","provider":"gemini"') + text(2,'replace','Gemini only') + end(3)));
    await open();
    const selector = screen.getByRole('combobox', {name: 'Cloud provider'});
    expect(selector.value).toBe('gemini');
    expect(screen.getByText(/run locally in memory/)).toBeInTheDocument();
    submit('For Google');
    await screen.findByText('Gemini only');
    expect(JSON.parse(fetch.mock.calls[1][1].body).provider).toBe('gemini');
    fireEvent.change(screen.getByRole('textbox'), {target: {value: 'private draft'}});
    fireEvent.change(selector,{target:{value:'openai'}});
    expect(screen.queryByText('Gemini only')).toBeNull();
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(screen.getByText(/run locally in memory/)).toBeInTheDocument();
    fireEvent.change(selector,{target:{value:'gemini'}});
    expect(screen.getByText('Gemini only')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(savedConversation('gemini').session).toBe(session);
    expect(savedConversation('openai').session).toBeNull();
    const receive = jest.fn();
    await expect(readEvents(chunks(first('send') + end(2)), request, null, receive, 'gemini')).rejects.toMatchObject({code:'INVALID_STREAM'});
    expect(receive).not.toHaveBeenCalled();
});

test('legacy pointers migrate to OpenAI and an outstanding turn pins the recipient on refresh', async () => {
    sessionStorage.setItem('quantCompass.agent.session',session);
    sessionStorage.setItem('quantCompass.agent.pending',request);
    global.fetch.mockResolvedValueOnce(asJson({enabled:true,default_provider:'gemini',providers:{
        openai:{configured:true},gemini:{configured:true}}}));
    await open();
    const selector = screen.getByRole('combobox',{name:'Cloud provider'});
    expect(selector).toHaveValue('openai');
    expect(selector).toBeDisabled();
    expect(savedConversation('openai')).toEqual({session,pending:request});
    expect(savedConversation('gemini')).toEqual({session:null,pending:null});
    expect(sessionStorage.getItem('quantCompass.agent.pending')).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
});

test('settings panel saves local API key with mask, tests connection, and supports wide toggle & Enter send', async () => {
    const unconfigured = {
        enabled: true,
        default_provider: null,
        providers: {
            gemini: {configured: false, model: null, default_model: 'gemini-2.5-flash', key_source: 'none', base_url: null, use_system_proxy: false},
            openai: {configured: false, model: null, default_model: 'gpt-4.1-mini', key_source: 'none', base_url: null, use_system_proxy: false}
        }
    };
    const configured = {
        enabled: true,
        default_provider: 'gemini',
        providers: {
            gemini: {configured: true, model: 'gemini-2.5-flash', default_model: 'gemini-2.5-flash', key_source: 'local', api_key_masked: 'AIza••••9876', base_url: 'https://proxy.example.com', use_system_proxy: true},
            openai: unconfigured.providers.openai
        }
    };
    global.fetch
        .mockResolvedValueOnce(asJson(unconfigured))
        .mockResolvedValueOnce(asJson(configured))
        .mockResolvedValueOnce(asJson({ok: true, provider: 'gemini', model: 'gemini-2.5-flash', latency_ms: 42, detail: 'ok'}))
        .mockResolvedValueOnce(chunks(first('send').replace('"mode":"send"', '"mode":"send","provider":"gemini"') + text(2, 'replace', 'Ready reply') + end(3)));

    await open();
    const drawer = screen.getByRole('dialog');
    expect(drawer).not.toHaveClass('is-wide');
    fireEvent.click(button('Wide view'));
    expect(drawer).toHaveClass('is-wide');
    expect(localStorage.getItem('quantCompass.agent.wide')).toBe('true');

    fireEvent.click(button('Configure API'));
    fireEvent.change(screen.getByLabelText('API Key'), {target: {value: 'AIzaTestKey9876'}});
    fireEvent.change(screen.getByLabelText(/Custom Base URL/), {target: {value: 'https://proxy.example.com'}});
    fireEvent.click(screen.getByRole('checkbox', {name: /Use system/}));
    fireEvent.click(button('Test connection'));

    expect(await screen.findByText(/Connected · gemini-2\.5-flash \(42 ms\)/)).toBeVisible();
    const putPayload = JSON.parse(fetch.mock.calls[1][1].body);
    expect(putPayload.default_provider).toBe('gemini');
    expect(putPayload.providers.gemini.api_key).toBe('AIzaTestKey9876');
    expect(putPayload.providers.gemini.use_system_proxy).toBe(true);
    expect(screen.getByText(/AIza••••9876/)).toBeVisible();

    fireEvent.click(button('Chat'));
    const textbox = screen.getByRole('textbox');
    fireEvent.change(textbox, {target: {value: 'Line 1'}});
    fireEvent.keyDown(textbox, {key: 'Enter', shiftKey: true});
    expect(fetch).toHaveBeenCalledTimes(3);
    fireEvent.keyDown(textbox, {key: 'Enter'});
    expect(await screen.findByText('Ready reply')).toBeVisible();
});

test('a queued stop for a rejected request cannot cancel its successor', async () => {
    const next = 'f0a57bf6-0c3d-4fc9-a664-aa9c6e891061';
    global.crypto.randomUUID = jest.fn().mockReturnValueOnce(request).mockReturnValueOnce(next);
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
});

test('recovers seamlessly when a stale session_id from before a restart triggers SESSION_NOT_FOUND on send', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000001';
    const geminiStatus = asJson({
        enabled: true,
        default_provider: 'gemini',
        providers: {
            gemini: {configured: true, model: 'gemini-2.5-flash'},
            openai: {configured: false, model: null}
        }
    });
    saveConversation(staleSession, null, 'gemini');
    sessionStorage.setItem('quantCompass.agent.provider', 'gemini');
    global.fetch
        .mockResolvedValueOnce(geminiStatus)
        .mockResolvedValueOnce(asJson({error: {code: 'SESSION_NOT_FOUND', message: 'This workspace session is unavailable.', retryable: false}}, false))
        .mockResolvedValueOnce(chunks(
            first('send').replace('"mode":"send"', '"mode":"send","provider":"gemini"')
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
    expect(retryChatBody.provider).toBe('gemini');
    expect(retryChatBody.message).toBe('用白话解释一下我基金池里这些基金分别起什么作用?');
    expect(savedConversation('gemini')).toEqual({session, pending: null});
});

test('status header reconciles stale sessionStorage before sending so first question after restart never 404s', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000002';
    const statusWithLiveHeader = {
        ok: true,
        headers: {get: name => name.toLowerCase() === 'x-agent-live-providers' ? '' : null},
        json: async () => ({
            enabled: true,
            default_provider: 'gemini',
            providers: {
                gemini: {configured: true, model: 'gemini-2.5-flash'},
                openai: {configured: false, model: null}
            }
        })
    };
    saveConversation(staleSession, null, 'gemini');
    sessionStorage.setItem('quantCompass.agent.provider', 'gemini');
    global.fetch
        .mockResolvedValueOnce(statusWithLiveHeader)
        .mockResolvedValueOnce(chunks(
            first('send').replace('"mode":"send"', '"mode":"send","provider":"gemini"')
            + text(2, 'replace', 'Fresh session reply')
            + end(3)
        ));

    await open();
    expect(savedConversation('gemini')).toEqual({session: null, pending: null});
    expect(button('Clear conversation')).toBeDisabled();

    submit('Fresh question');
    expect(await screen.findByText('Fresh session reply')).toBeVisible();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(fetch.mock.calls[1][1].body).session_id).toBeNull();
    expect(savedConversation('gemini')).toEqual({session, pending: null});
});

test('re-initializes owner cookie and rotates session when backend restarts while drawer is open', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000003';
    const geminiStatus = asJson({
        enabled: true,
        default_provider: 'gemini',
        providers: {
            gemini: {configured: true, model: 'gemini-2.5-flash'},
            openai: {configured: false, model: null}
        }
    });
    saveConversation(staleSession, null, 'gemini');
    sessionStorage.setItem('quantCompass.agent.provider', 'gemini');
    global.fetch
        .mockResolvedValueOnce(geminiStatus)
        .mockResolvedValueOnce(asJson({error: {code: 'ORIGIN_FORBIDDEN', message: 'Initialize the local workbench session first.'}}, false))
        .mockResolvedValueOnce(geminiStatus)
        .mockResolvedValueOnce(chunks(
            first('send').replace('"mode":"send"', '"mode":"send","provider":"gemini"')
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
    saveConversation(staleSession, request, 'openai');
    global.fetch
        .mockResolvedValueOnce(status())
        .mockResolvedValueOnce(asJson({error: {code: 'SESSION_NOT_FOUND', message: 'This workspace session is unavailable.', retryable: false}}, false));

    await open();
    fireEvent.click(button('Recover turn'));

    expect(await screen.findByText('Failed')).toBeVisible();
    expect(screen.queryByText(/Turn status is unconfirmed/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', {name: 'Start a new local conversation'})).toBeVisible();
    expect(savedConversation('openai').pending).toBeNull();
});

test('clear on an already-gone backend session resets cleanly without trapping the user', async () => {
    const staleSession = '00000000-0000-4000-8000-000000000005';
    saveConversation(staleSession, null, 'openai');
    global.fetch
        .mockResolvedValueOnce(status())
        .mockResolvedValueOnce(asJson({error: {code: 'SESSION_NOT_FOUND', message: 'This workspace session is unavailable.'}}, false));

    await open();
    fireEvent.click(button('Clear conversation'));

    await waitFor(() => expect(savedConversation('openai')).toEqual({session: null, pending: null}));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', {name: 'Start a new local conversation'})).not.toBeInTheDocument();
});
