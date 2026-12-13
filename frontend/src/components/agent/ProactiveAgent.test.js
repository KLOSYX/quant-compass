import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { TextDecoder, TextEncoder } from 'util';
import { LanguageProvider } from '../../LanguageContext';
import AgentDrawer from './AgentDrawer';
import AgentRadarBar from './AgentRadarBar';
import { parseBriefSections } from './AgentBriefRenderer';
import { buildCioBriefRequest, deriveProactiveSignals } from './proactiveSignals';
import { bindRecommendation } from './AgentContextBuilder';

const requestId = 'a8c8b03c-279d-4a5c-a011-ccb1dd611114';
const sessionId = '19e0aa79-13f7-4eb5-b330-328ba209f381';
const decisionHash = 'b'.repeat(64);

const asJson = (value, ok = true) => ({ ok, json: async () => value });
const sseEvent = (event, seq, fields) => `event: ${event}\r\ndata: ${JSON.stringify({
    v: 1, session_id: sessionId, request_id: requestId, seq, ...fields
})}\r\n\r\n`;

function sseStream(payload) {
    const bytes = new TextEncoder().encode(payload);
    let sent = false;
    return {
        ok: true,
        headers: { get: () => 'text/event-stream; charset=utf-8' },
        body: {
            getReader: () => ({
                read: async () => {
                    if (sent) return { done: true };
                    sent = true;
                    return { done: false, value: bytes };
                },
                cancel: async () => {},
                releaseLock: () => {}
            })
        }
    };
}

function makePlanWorkbench() {
    const submission = { inputs: JSON.stringify({ fund_codes: ['Z'] }), names: { Z: 'Fund Z' } };
    const rec = {
        decision_hash: decisionHash,
        asset_categories: { Z: 'equity' },
        cash_reserve_shortfall: 250,
        pending_sale_proceeds: 120,
        target_reached: false,
        execution_allocation: { unspent_budget: 400, fallback_used: false },
        fund_advice: [{ code: 'Z', name: 'Fund Z', limit_applied: true, action: 'Buy', amount: 1000 }],
        rebalancing: { conditional_buys_after_settlement: { Z: 120 } },
        optimizer_info: { cvar_preference_exceeded: true }
    };
    const binding = bindRecommendation(submission, rec);
    return {
        activeView: 'monthly',
        monthlyStep: 3,
        fundCodes: ['Z'],
        fundNames: { Z: 'Fund Z' },
        fundAssetCategories: { Z: 'equity' },
        confirmedPoint: { weights: { Z: 1 } },
        recommendationResult: rec,
        submittedPlan: submission,
        binding,
        planInputs: submission.inputs,
        isCurrentPlan: true,
        monthlyInvestment: 3000,
        currentCash: 500
    };
}

beforeEach(() => {
    sessionStorage.clear();
    localStorage.clear();
    localStorage.setItem('appLanguage', 'zh');
    global.TextDecoder = TextDecoder;
    global.crypto = { randomUUID: () => requestId };
    global.fetch = jest.fn();
});

afterEach(() => {
    delete global.fetch;
});

test('deriveProactiveSignals detects deterministic anomalies without financial re-derivation', () => {
    const wb = makePlanWorkbench();
    const { signals, signalCodes } = deriveProactiveSignals(wb, key => key);
    expect(signalCodes).toEqual(expect.arrayContaining([
        'plan_ready',
        'cash_reserve_shortfall',
        'purchase_limit_applied',
        'unspent_cash_remaining',
        'pending_settlement',
        'target_not_reached',
        'risk_preference_exceeded'
    ]));
    expect(signals[0].id).toBe('cash_reserve_shortfall');
    expect(signals[0].severity).toBe('high');

    // Verify real backend build_history_window_summary fields trigger history_window_short
    const withShortHistory = {
        ...wb,
        analysisResult: {
            history_window: {
                is_truncated: true,
                short_sample_level: 'warning',
                needs_attention: true,
                limiting_funds: [{ code: 'Z' }]
            }
        }
    };
    expect(deriveProactiveSignals(withShortHistory, key => key).signalCodes).toContain('history_window_short');
});

test('closing AgentDrawer clears deferredTrigger so abandoned intent never auto-fires later', async () => {
    const wb = makePlanWorkbench();
    global.fetch
        .mockResolvedValueOnce(asJson({
            enabled: true,
            default_provider: null,
            providers: {
                gemini: { configured: false, model: null, retention: 'local_session' },
                openai: { configured: false, model: null, retention: 'local_session' }
            }
        }))
        .mockResolvedValueOnce(asJson({
            enabled: true,
            default_provider: 'gemini',
            providers: {
                gemini: { configured: true, model: 'gemini-2.5-flash', retention: 'local_session' },
                openai: { configured: false, model: null, retention: 'local_session' }
            }
        }));

    const trigger = buildCioBriefRequest(k => k);
    render(
        <LanguageProvider>
            <AgentDrawer workbench={wb} pendingTrigger={trigger} onTriggerConsumed={jest.fn()} />
        </LanguageProvider>
    );
    await waitFor(() => expect(screen.getByRole('button', { name: '关闭助手' })).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '关闭助手' }));
    // Reopen drawer later when API is ready — abandoned trigger MUST NOT auto-call /api/agent/chat
    fireEvent.click(screen.getByRole('button', { name: '工作台助手' }));
    await waitFor(() => expect(screen.getByText(/gemini-2.5-flash/)).toBeInTheDocument());
    expect(global.fetch).toHaveBeenCalledTimes(2);
});

test('parseBriefSections splits 4-section IC brief safely into structured cards', () => {
    const text = '① 本月为何这样买/卖：优先补齐低配标的。\n② 相比上月配置漂移变化：半 L1 漂移收窄。\n③ 滞留 Cash 与复查条件：400 元受月限额滞留。\n④ 当前组合最大的 1 个隐性风险点：<b>集中度偏高</b>。';
    const parsed = parseBriefSections(text);
    expect(parsed.sections).toHaveLength(4);
    expect(parsed.sections[0].marker).toBe('①');
    expect(parsed.sections[3].body).toContain('<b>集中度偏高</b>');
});

test('one-click CIO brief trigger auto-opens drawer, streams 4-part cards safely, and renders follow-ups', async () => {
    const wb = makePlanWorkbench();
    const briefReply = [
        '① 本月为何这样买/卖：按目标权重补齐 Fund Z 1000 元。',
        '② 相比上月配置漂移变化：相比上月收窄 2.1%。',
        '③ 滞留 Cash 的资金与复查条件：400 元因月限额留存 Cash，待下月额度重置复查。',
        '④ 当前组合最大的 1 个隐性风险点：单一标的集中度 <script>alert(1)</script> 过高（历史估计）。'
    ].join('\n');

    global.fetch
        .mockResolvedValueOnce(asJson({
            enabled: true,
            default_provider: 'gemini',
            providers: {
                gemini: { configured: true, model: 'gemini-2.5-flash', retention: 'local_session' },
                openai: { configured: false, model: null, retention: 'local_session' }
            }
        }))
        .mockResolvedValueOnce(sseStream(
            sseEvent('session', 1, { mode: 'send', provider: 'gemini', stage: 'recommendation', plan_status: 'current', decision_hash: decisionHash })
            + sseEvent('tool_start', 2, { tool: 'get_portfolio_diagnostics', tool_id: 't1' })
            + sseEvent('tool_result', 3, { tool: 'get_portfolio_diagnostics', tool_id: 't1', status: 'ok', error: null, data: { drift_vs_previous: { status: 'no_previous_plan' } } })
            + sseEvent('text_delta', 4, { part_id: 'p1', output_index: 0, content_index: 0, op: 'append', text: briefReply })
            + sseEvent('done', 5, { status: 'completed' })
        ));

    const trigger = buildCioBriefRequest(k => k);
    const onConsumed = jest.fn();
    render(
        <LanguageProvider>
            <AgentDrawer workbench={wb} pendingTrigger={trigger} onTriggerConsumed={onConsumed} />
        </LanguageProvider>
    );

    expect(onConsumed).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByText('本月为何这样买/卖')).toBeInTheDocument());
    expect(screen.getByText('相比上月配置漂移变化')).toBeInTheDocument();
    expect(screen.getByText('滞留 Cash 的资金与复查条件')).toBeInTheDocument();
    expect(screen.getByText('当前组合最大的 1 个隐性风险点')).toBeInTheDocument();
    // Strict XSS safety: HTML tag rendered as plain text node, never executed
    expect(screen.getByText(/<script>alert\(1\)<\/script>/).querySelector('script')).toBeNull();
    // Contextual follow-up chips appear after completion
    expect(screen.getByRole('button', { name: /本月多投 ¥2,000/ })).toBeInTheDocument();
    // Payload sent sanitized status_signals without raw holdings
    const sentBody = JSON.parse(global.fetch.mock.calls[1][1].body);
    expect(sentBody.workbench_context.status_signals).toContain('cash_reserve_shortfall');
});

test('AgentRadarBar triggers onAskAgent for both home and recommendation variants', () => {
    const wb = makePlanWorkbench();
    const onAskAgent = jest.fn();
    render(
        <LanguageProvider>
            <AgentRadarBar variant="recommendation" onAskAgent={onAskAgent} />
            <AgentRadarBar variant="home" workbench={wb} onAskAgent={onAskAgent} />
        </LanguageProvider>
    );

    fireEvent.click(screen.getByRole('button', { name: /一键生成本月 CIO 复盘简报/ }));
    expect(onAskAgent).toHaveBeenCalledWith(expect.objectContaining({ kind: 'cio_brief', scope: 'recommendation' }));

    fireEvent.click(screen.getByRole('button', { name: /分析修复路径/ }));
    expect(onAskAgent).toHaveBeenCalledWith(expect.objectContaining({ id: 'cash_reserve_shortfall' }));
});

test('intermediate tool steps collapse into a single ChatGPT-style summary group and TOOL_LIMIT renders friendly copy', async () => {
    const wb = makePlanWorkbench();
    const tools = [
        ['explain_plan_reconciliation', 't1', { scope: 'all' }],
        ['get_decision_history', 't2', { count: 1 }],
        ['get_portfolio_diagnostics', 't3', { drift_vs_previous: { status: 'no_previous_plan' } }],
        ['inspect_asset', 't4', { code: '000001' }],
        ['get_workbench_snapshot', 't5', { section: 'assets' }],
        ['get_workbench_snapshot', 't6', { section: 'holdings_budget' }],
        ['get_workbench_snapshot', 't7', { section: 'recommendation' }]
    ];
    let seq = 1;
    const events = [sseEvent('session', seq++, { mode: 'send', provider: 'gemini', stage: 'recommendation', plan_status: 'current', decision_hash: decisionHash })];
    for (const [tool, toolId, data] of tools) {
        events.push(sseEvent('tool_start', seq++, { tool, tool_id: toolId }));
        events.push(sseEvent('tool_result', seq++, { tool, tool_id: toolId, status: 'ok', error: null, data }));
    }
    events.push(sseEvent('error', seq++, { code: 'TOOL_LIMIT', message: 'The turn exceeded its local tool limit.' }));
    events.push(sseEvent('done', seq++, { status: 'failed' }));

    global.fetch
        .mockResolvedValueOnce(asJson({
            enabled: true,
            default_provider: 'gemini',
            providers: {
                gemini: { configured: true, model: 'gemini-2.5-flash', retention: 'local_session' },
                openai: { configured: false, model: null, retention: 'local_session' }
            }
        }))
        .mockResolvedValueOnce(sseStream(events.join('')));

    render(
        <LanguageProvider>
            <AgentDrawer workbench={wb} pendingTrigger={buildCioBriefRequest(k => k)} onTriggerConsumed={jest.fn()} />
        </LanguageProvider>
    );

    const groupSummary = await screen.findByText('分析中断 · 已执行 7 次工具');
    expect(groupSummary).toBeInTheDocument();
    const groupDetails = groupSummary.closest('details');
    expect(groupDetails).not.toHaveAttribute('open');
    expect(document.querySelectorAll('.agent-steps-group')).toHaveLength(1);
    expect(document.querySelectorAll('.agent-step-item')).toHaveLength(7);
    const stepsList = groupDetails.querySelector('.agent-steps-list');
    expect(stepsList).toHaveTextContent('资产配置');
    expect(stepsList).toHaveTextContent('持仓与预算');
    expect(screen.getByText(/本轮工具调用次数已达上限，请缩小提问范围后重试。/)).toBeVisible();
    expect(screen.getByText(/失败 · TOOL_LIMIT/)).toBeVisible();
});

test('mixed simulation and intermediate tools keep comparison inline while cancelled steps report interrupted in English', async () => {
    localStorage.setItem('appLanguage', 'en');
    const wb = makePlanWorkbench();
    const projection = value => ({ rows: [{ code: 'Z', gross_buy: value }], cash: {}, fees: {}, settlement: {}, deviations: {} });
    global.fetch
        .mockResolvedValueOnce(asJson({
            enabled: true,
            default_provider: 'gemini',
            providers: {
                gemini: { configured: true, model: 'gemini-2.5-flash', retention: 'local_session' },
                openai: { configured: false, model: null, retention: 'local_session' }
            }
        }))
        .mockResolvedValueOnce(sseStream(
            sseEvent('session', 1, { mode: 'send', provider: 'gemini', stage: 'recommendation', plan_status: 'current', decision_hash: decisionHash })
            + sseEvent('tool_start', 2, { tool: 'explain_plan_reconciliation', tool_id: 't1' })
            + sseEvent('tool_result', 3, { tool: 'explain_plan_reconciliation', tool_id: 't1', status: 'ok', error: null, data: { scope: 'cash' } })
            + sseEvent('tool_start', 4, { tool: 'get_workbench_snapshot', tool_id: 't2' })
            + sseEvent('tool_result', 5, { tool: 'get_workbench_snapshot', tool_id: 't2', status: 'ok', error: null, data: { section: 'assets' } })
            + sseEvent('tool_start', 6, { tool: 'simulate_what_if', tool_id: 't3' })
            + sseEvent('tool_result', 7, {
                tool: 'simulate_what_if',
                tool_id: 't3',
                status: 'ok',
                error: null,
                data: {
                    kind: 'simulation',
                    as_of: '2026-12-13',
                    assumptions: { monthly_budget_delta: 2000 },
                    baseline: projection(100),
                    scenario: projection(125.5),
                    delta: { rows: [{ code: 'Z', gross_buy: 25.5 }] }
                }
            })
            + sseEvent('done', 8, { status: 'cancelled' })
        ));

    render(
        <LanguageProvider>
            <AgentDrawer workbench={wb} pendingTrigger={buildCioBriefRequest(k => k)} onTriggerConsumed={jest.fn()} />
        </LanguageProvider>
    );

    expect(await screen.findByText('Interrupted · 2 tool calls')).toBeInTheDocument();
    expect(screen.getByText('Plan reconciliation, Workbench snapshot')).toBeInTheDocument();
    expect(screen.getByText(/¥25\.50/)).toBeVisible();
    const simCard = document.querySelector('details.agent-card');
    expect(simCard).toHaveAttribute('open');
    expect(simCard.querySelector('summary.agent-card-summary .agent-steps-chevron')).toBeInTheDocument();
    expect(simCard.querySelector('summary.agent-card-summary .agent-step-ok')).toBeInTheDocument();
    expect(simCard.querySelector('.agent-card-body')).toBeInTheDocument();
    expect(document.querySelector('details.agent-steps-group')).not.toHaveAttribute('open');
});

test('run_python_analysis tool card renders computed result, stdout, and code safely without XSS', async () => {
    const wb = makePlanWorkbench();
    global.fetch
        .mockResolvedValueOnce(asJson({
            enabled: true,
            default_provider: 'gemini',
            providers: {
                gemini: { configured: true, model: 'gemini-2.5-flash', retention: 'local_session' },
                openai: { configured: false, model: null, retention: 'local_session' }
            }
        }))
        .mockResolvedValueOnce(sseStream(
            sseEvent('session', 1, { mode: 'send', provider: 'gemini', stage: 'recommendation', plan_status: 'current', decision_hash: decisionHash })
            + sseEvent('tool_start', 2, { tool: 'run_python_analysis', tool_id: 'py1' })
            + sseEvent('tool_result', 3, {
                tool: 'run_python_analysis',
                tool_id: 'py1',
                status: 'ok',
                error: null,
                data: {
                    kind: 'python_analysis',
                    purpose: '计算组合夏普与95% CVaR',
                    code: 'result = {"sharpe": 1.24} # <script>alert(1)</script>',
                    stdout: 'sharpe=1.24',
                    stdout_truncated: false,
                    has_result: true,
                    result: { sharpe: 1.24 },
                    non_finite_sanitized: false,
                    packages_used: ['numpy', 'scipy'],
                    as_of: '2026-12-13',
                    elapsed_ms: 42
                }
            })
            + sseEvent('text_delta', 4, { part_id: 'p1', output_index: 0, content_index: 0, op: 'append', text: '夏普比率为 1.24（历史估计）。' })
            + sseEvent('done', 5, { status: 'completed' })
        ));

    render(
        <LanguageProvider>
            <AgentDrawer workbench={wb} pendingTrigger={buildCioBriefRequest(k => k)} onTriggerConsumed={jest.fn()} />
        </LanguageProvider>
    );

    await screen.findByText('夏普比率为 1.24（历史估计）。');
    expect(screen.getByText('已分析 · 调用 1 次工具')).toBeInTheDocument();
    expect(screen.getAllByText('计算组合夏普与95% CVaR').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('sharpe=1.24')).toBeInTheDocument();
    const codeBlock = screen.getByText(/<script>alert\(1\)<\/script>/);
    expect(codeBlock.querySelector('script')).toBeNull();
});
