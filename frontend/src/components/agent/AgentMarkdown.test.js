import React from 'react';
import { render, screen } from '@testing-library/react';
import { LanguageProvider } from '../../LanguageContext';
import AgentMarkdown from './AgentMarkdown';
import AgentBriefRenderer, { parseBriefSections } from './AgentBriefRenderer';

function renderBrief(text, kind = 'cio_brief', status = 'completed') {
    const turn = {
        id: 'turn-1',
        kind,
        status,
        parts: {
            p1: { part_id: 'p1', output_index: 0, content_index: 0, text }
        }
    };
    return render(
        <LanguageProvider>
            <AgentBriefRenderer turn={turn} workbench={{}} canFollowUp={false} onFollowUp={jest.fn()} />
        </LanguageProvider>
    );
}

beforeEach(() => {
    localStorage.setItem('appLanguage', 'zh');
});

test('renders CIO brief markdown from real Gemini output without raw ** or backticks', () => {
    const reply = [
        '① **本月为何这样买/卖及偏离度变化**',
        '本方案生成于 `2026-12-13`，状态为“待人工复核”（`manual_review_required`）。',
        '- **拟卖出（总额 `551,176.35` 元，卖出费 `129.31` 元） **：减持超配资产。',
        '- **偏离度移动**：L1 权重漂移将从 **`66.07%`** 收窄至 **`45.89%`**。',
        '② **相比上月配置漂移变化：** 暂无可对比的历史方案。',
        '③ 滞留 Cash 与复查条件：剩余 `100.00` 元滞留 Cash。',
        '④ 当前组合最大的 1 个隐性风险点：单一标的集中度偏高（历史估计）。'
    ].join('\n');

    const { container } = renderBrief(reply);

    const heading = screen.getByRole('heading', { level: 4, name: '本月为何这样买/卖及偏离度变化' });
    expect(heading).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 4, name: '相比上月配置漂移变化' })).toBeInTheDocument();

    const listItems = container.querySelectorAll('li');
    expect(listItems).toHaveLength(2);
    expect(listItems[0].querySelector('strong')).toHaveTextContent('拟卖出（总额 551,176.35 元，卖出费 129.31 元）');
    expect(listItems[0].querySelectorAll('code')).toHaveLength(2);
    expect(listItems[1].querySelector('strong code')).toHaveTextContent('66.07%');

    const codes = [...container.querySelectorAll('code')].map(el => el.textContent);
    expect(codes).toContain('manual_review_required');
    expect(codes).toContain('45.89%');
    expect(container.textContent).not.toContain('**');
    expect(container.textContent).not.toContain('`');
});

test('renders standard chat markdown blocks, nested lists, tables, and code fences', () => {
    const md = [
        '### 执行摘要',
        '',
        '1. **第一步**：确认 *目标权重* 与 ~~旧计划~~。',
        '   - 子项：检查 `manual_review_required` 状态',
        '   - 嵌套 ***重点强调*** 与 **加粗 *斜体***',
        '',
        '> 提示：历史风险仅供参考。',
        '',
        '| 标的 | 金额 | 方向 |',
        '| :--- | ---: | :---: |',
        '| 012643 | 16,210.81 | 买入 |',
        '',
        '```json',
        '{"status": "ok"}',
        '```',
        '',
        '---',
        '',
        '详情见 [策略文档](https://example.com/docs_(v1)) 与 \\*保留星号\\*。'
    ].join('\n');

    const { container } = render(<AgentMarkdown content={md} />);

    expect(container.querySelector('h5.agent-md-heading')).toHaveTextContent('执行摘要');
    expect(container.querySelector('ol > li > p > strong')).toHaveTextContent('第一步');
    expect(container.querySelector('ol > li > p > em')).toHaveTextContent('目标权重');
    expect(container.querySelector('ol > li > p > del')).toHaveTextContent('旧计划');
    expect(container.querySelectorAll('ol ul li')).toHaveLength(2);
    expect(container.querySelector('blockquote.agent-md-quote')).toHaveTextContent('提示：历史风险仅供参考。');

    const table = container.querySelector('table');
    expect(table.querySelectorAll('thead th')).toHaveLength(3);
    expect(table.querySelectorAll('tbody tr')).toHaveLength(1);
    expect(table.querySelectorAll('tbody td')[1]).toHaveStyle({ textAlign: 'right' });

    const preCode = container.querySelector('pre.agent-md-pre code.language-json');
    expect(preCode).toHaveTextContent('{"status": "ok"}');
    expect(container.querySelector('hr.agent-md-hr')).toBeInTheDocument();

    const link = screen.getByRole('link', { name: '策略文档' });
    expect(link).toHaveAttribute('href', 'https://example.com/docs_(v1)');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(container.textContent).toContain('*保留星号*');
});

test('prevents XSS, blocks unsafe link protocols, preserves snake_case, and tolerates streaming partials', () => {
    const md = [
        '保留标识 manual_review_required 与 _斜体_。',
        '恶意链接 [点我](javascript:alert(1))、[反斜杠](/\\evil.com)、[伪协议](http:evil.com) 和 <img src=x onerror=alert(1)>。',
        '未闭合 **流式加粗 与 `未闭合代码',
        '```python',
        'print("streaming")'
    ].join('\n');

    const { container } = render(<AgentMarkdown content={md} />);

    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('a')).toBeNull();
    expect(container.textContent).toContain('manual_review_required');
    expect(container.querySelector('em')).toHaveTextContent('斜体');
    expect(container.textContent).toContain('<img src=x onerror=alert(1)>');
    expect(container.textContent).toContain('未闭合 **流式加粗 与 `未闭合代码');
    expect(container.querySelector('pre code')).toHaveTextContent('print("streaming")');
});

test('supports nested code/blockquotes inside list items and caps deep block recursion', () => {
    const md = [
        '- 第一项',
        '  > 嵌套引用',
        '  ```json',
        '  {"nested": true}',
        '  ```',
        '- 第二项'
    ].join('\n');

    const { container } = render(<AgentMarkdown content={md} />);
    const items = container.querySelectorAll('ul > li');
    expect(items).toHaveLength(2);
    expect(items[0].querySelector('blockquote.agent-md-quote')).toHaveTextContent('嵌套引用');
    expect(items[0].querySelector('pre.agent-md-pre code.language-json')).toHaveTextContent('{"nested": true}');

    const deepQuotes = `${'> '.repeat(25)}deeply nested`;
    const { container: deepContainer } = render(<AgentMarkdown content={deepQuotes} />);
    expect(deepContainer.textContent).toContain('deeply nested');
});

test('parseBriefSections cleans markdown prefixes and colon-inside-bold headings', () => {
    const text = [
        '### **① 本月为何这样买/卖**',
        '买入低配标的。',
        '- **② 相比上月漂移：** 收窄 5%。'
    ].join('\n');

    const parsed = parseBriefSections(text);
    expect(parsed.intro).toBe('');
    expect(parsed.sections).toHaveLength(2);
    expect(parsed.sections[0]).toEqual({
        marker: '①',
        heading: '本月为何这样买/卖',
        body: '买入低配标的。'
    });
    expect(parsed.sections[1]).toEqual({
        marker: '②',
        heading: '相比上月漂移',
        body: '收窄 5%。'
    });
});

test('CIO brief cards never duplicate circled numbers in headings when falling back or repeated', () => {
    const reply = [
        '① 本月生成的方案属于“再平衡 + 增量定投”执行（目前实际成交为 0 笔，以下均为基于已确认目标的测算）。',
        '② ② **相比上月漂移变化：** 收窄 1.5%。',
        '③ **③ 滞留资金拆解：** 暂留 Cash 100 元。'
    ].join('\n');

    const { container } = renderBrief(reply);

    const headings = screen.getAllByRole('heading', { level: 4 });
    expect(headings.map(el => el.textContent)).toEqual([
        '本月为何这样买/卖',
        '相比上月漂移变化',
        '滞留资金拆解'
    ]);
    expect(document.querySelectorAll('.ic-brief-num')).toHaveLength(3);
    expect(container.textContent).not.toContain('**');
});
