import React from 'react';

const ESCAPABLE_PUNCTUATION = /^\\([\\`*_~[\]()#+\-.!|>])/;
const SAFE_URL = /^(?:https?:\/\/|mailto:|\/(?![/\\])|\.\.?\/|#)/i;
const WORD_CHAR = /[A-Za-z0-9_]/;
const HR_RE = /^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})\s*$/;
const MAX_DEPTH = 12;

function isSafeUrl(raw) {
    const url = String(raw || '').trim();
    return Boolean(url) && !/[\x00-\x1f\x7f]/.test(url) && SAFE_URL.test(url);
}

function stripLinkTitle(raw) {
    const trimmed = raw.trim();
    const angle = trimmed.match(/^<([^>\s]+)>\s*(?:(["'])(?:\\.|[^\\])*\2)?$/);
    if (angle) return angle[1];
    const titled = trimmed.match(/^(\S+?)\s+(?:(["'])(?:\\.|[^\\])*\2|\([^)]*\))$/);
    return titled ? titled[1] : trimmed;
}

function skipCodeSpan(text, start) {
    let ticks = 0;
    while (text[start + ticks] === '`') ticks += 1;
    if (!ticks) return -1;
    for (let pos = start + ticks; pos < text.length;) {
        if (text[pos] !== '`') {
            pos += 1;
            continue;
        }
        let run = 0;
        while (text[pos + run] === '`') run += 1;
        if (run === ticks) return pos + run;
        pos += run;
    }
    return -1;
}

function findClosingDelimiter(
    text,
    from,
    marker,
    { allowSpace = false, wordBoundary = false, single = false } = {}
) {
    for (let pos = from; pos < text.length; pos += 1) {
        if (text[pos] === '\\' && pos + 1 < text.length) {
            pos += 1;
            continue;
        }
        if (text[pos] === '`') {
            const after = skipCodeSpan(text, pos);
            if (after !== -1) {
                pos = after - 1;
                continue;
            }
        }
        if (!text.startsWith(marker, pos)) continue;
        if (single && text.startsWith(marker + marker, pos)) {
            pos += 1;
            continue;
        }
        const prev = pos > 0 ? text[pos - 1] : '';
        const next = text[pos + marker.length] || '';
        if (marker === '**' && next === '*' && text[pos + 3] !== '*') {
            const inner = text.slice(from, pos).replace(/\*\*/g, '');
            if ((inner.match(/\*/g) || []).length % 2 === 1) continue;
        }
        const boundaryOk = !wordBoundary || !WORD_CHAR.test(next);
        const spaceOk = allowSpace || (prev && !/\s/.test(prev));
        if (spaceOk && boundaryOk && text.slice(from, pos).trim()) {
            return pos;
        }
    }
    return -1;
}

function parseLink(text, start) {
    let pos = start + 1;
    for (; pos < text.length; pos += 1) {
        if (text[pos] === '\\' && pos + 1 < text.length) {
            pos += 1;
            continue;
        }
        if (text[pos] === '`') {
            const after = skipCodeSpan(text, pos);
            if (after !== -1) {
                pos = after - 1;
                continue;
            }
        }
        if (text[pos] === '[' && text[pos - 1] !== '\\') return null;
        if (text[pos] === ']') break;
    }
    if (text[pos] !== ']' || text[pos + 1] !== '(') return null;
    let depth = 0;
    let end = -1;
    for (let j = pos + 1; j < text.length; j += 1) {
        if (text[j] === '\\' && j + 1 < text.length) {
            j += 1;
            continue;
        }
        if (text[j] === '(') {
            depth += 1;
        } else if (text[j] === ')') {
            depth -= 1;
            if (depth === 0) {
                end = j;
                break;
            }
        }
    }
    if (end === -1) return null;
    const label = text.slice(start + 1, pos);
    const url = stripLinkTitle(text.slice(pos + 2, end));
    if (!label || !isSafeUrl(url)) return null;
    return { label, url, external: /^https?:/i.test(url), next: end + 1 };
}

const INLINE_WRAPS = [
    ['**', 'strong', { allowLeading: true, allowSpace: true }],
    ['__', 'strong', { wordBoundary: true, allowSpace: true }],
    ['~~', 'del', { allowSpace: true }],
    ['*', 'em', { single: true }],
    ['_', 'em', { single: true, wordBoundary: true }]
];

function parseInline(text, keyPrefix, depth = 0) {
    if (!text) return [];
    if (depth > MAX_DEPTH) return [text];
    const nodes = [];
    let buffer = '';
    let pos = 0;
    const flush = () => {
        if (buffer) {
            nodes.push(buffer);
            buffer = '';
        }
    };

    while (pos < text.length) {
        const ch = text[pos];
        const escaped = ch === '\\' && text.slice(pos).match(ESCAPABLE_PUNCTUATION);
        if (escaped) {
            buffer += escaped[1];
            pos += 2;
            continue;
        }

        if (ch === '`') {
            const end = skipCodeSpan(text, pos);
            if (end !== -1) {
                let ticks = 0;
                while (text[pos + ticks] === '`') ticks += 1;
                let code = text.slice(pos + ticks, end - ticks);
                if (code.length >= 2 && code.startsWith(' ') && code.endsWith(' ') && /\S/.test(code)) {
                    code = code.slice(1, -1);
                }
                flush();
                nodes.push(<code key={`${keyPrefix}-c-${nodes.length}`}>{code}</code>);
                pos = end;
                continue;
            }
        }

        if (ch === '[') {
            const link = parseLink(text, pos);
            if (link) {
                flush();
                const linkKey = `${keyPrefix}-a-${nodes.length}`;
                nodes.push(
                    <a
                        key={linkKey}
                        href={link.url}
                        target={link.external ? '_blank' : undefined}
                        rel={link.external ? 'noopener noreferrer' : undefined}
                    >
                        {parseInline(link.label, linkKey, depth + 1)}
                    </a>
                );
                pos = link.next;
                continue;
            }
        }

        if (text.startsWith('***', pos) && text[pos + 3] && !/\s/.test(text[pos + 3])) {
            const end = findClosingDelimiter(text, pos + 3, '***', { allowSpace: true });
            if (end !== -1) {
                flush();
                const biKey = `${keyPrefix}-bi-${nodes.length}`;
                nodes.push(
                    <strong key={biKey}>
                        <em>{parseInline(text.slice(pos + 3, end), biKey, depth + 1)}</em>
                    </strong>
                );
                pos = end + 3;
                continue;
            }
        }

        let matched = false;
        for (const [marker, Tag, opts] of INLINE_WRAPS) {
            if (!text.startsWith(marker, pos)) continue;
            if (opts.single && text.startsWith(marker + marker, pos)) continue;
            const after = text[pos + marker.length] || '';
            if (!opts.allowLeading && (!after || /\s/.test(after))) continue;
            if (opts.wordBoundary && WORD_CHAR.test(pos > 0 ? text[pos - 1] : '')) continue;
            const end = findClosingDelimiter(text, pos + marker.length, marker, opts);
            if (end === -1) continue;
            flush();
            const key = `${keyPrefix}-${nodes.length}`;
            nodes.push(
                <Tag key={key}>{parseInline(text.slice(pos + marker.length, end), key, depth + 1)}</Tag>
            );
            pos = end + marker.length;
            matched = true;
            break;
        }
        if (matched) continue;

        buffer += ch;
        pos += 1;
    }
    flush();
    return nodes;
}

export function AgentMarkdownInline({ text }) {
    return String(text || '').replace(/\r\n?/g, '\n').split('\n').map((line, idx) => (
        <React.Fragment key={idx}>
            {idx > 0 && <br />}
            {parseInline(line.replace(/(?: {2,}|\\)$/, ''), `ln-${idx}`)}
        </React.Fragment>
    ));
}

function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
    if (trimmed.endsWith('|') && !trimmed.endsWith('\\|')) trimmed = trimmed.slice(0, -1);
    const cells = [];
    let current = '';
    for (let pos = 0; pos < trimmed.length; pos += 1) {
        if (trimmed[pos] === '\\' && trimmed[pos + 1] === '|') {
            current += '|';
            pos += 1;
        } else if (trimmed[pos] === '`') {
            const end = skipCodeSpan(trimmed, pos);
            if (end !== -1) {
                current += trimmed.slice(pos, end);
                pos = end - 1;
            } else {
                current += '`';
            }
        } else if (trimmed[pos] === '|') {
            cells.push(current.trim());
            current = '';
        } else {
            current += trimmed[pos];
        }
    }
    cells.push(current.trim());
    return cells;
}

function parseTableSeparator(line) {
    if (!line || !line.includes('-')) return null;
    const cells = splitTableRow(line);
    if (!cells.length || (!line.includes('|') && cells.length < 2)) return null;
    const alignments = [];
    for (const cell of cells) {
        if (!/^:?-{2,}:?$/.test(cell)) return null;
        if (cell.startsWith(':') && cell.endsWith(':')) alignments.push('center');
        else if (cell.endsWith(':')) alignments.push('right');
        else if (cell.startsWith(':')) alignments.push('left');
        else alignments.push(null);
    }
    return alignments;
}

function matchListItem(line) {
    const unordered = line.match(/^(\s*)([-*+])\s+(.*)$/);
    if (unordered) {
        return { indent: unordered[1].length, ordered: false, start: 1, content: unordered[3] };
    }
    const ordered = line.match(/^(\s*)(\d{1,9})[.)]\s+(.*)$/);
    if (!ordered) return null;
    return { indent: ordered[1].length, ordered: true, start: Number(ordered[2]), content: ordered[3] };
}

function isBlockStart(lines, idx) {
    const line = lines[idx];
    return Boolean(line && /\S/.test(line) && (
        /^\s{0,3}(?:`{3,}|~{3,}|#{1,6}(?:\s+|$)|>\s?)/.test(line)
        || HR_RE.test(line)
        || matchListItem(line)
        || (line.includes('|') && idx + 1 < lines.length && parseTableSeparator(lines[idx + 1]))
    ));
}

function parseBlocks(markdown, depth = 0) {
    const normalized = String(markdown || '').replace(/\r\n?/g, '\n');
    if (depth >= MAX_DEPTH) {
        return normalized.trim() ? [{ type: 'paragraph', text: normalized.trim() }] : [];
    }
    const lines = normalized.split('\n');
    const blocks = [];

    for (let idx = 0; idx < lines.length;) {
        const line = lines[idx];
        if (!line.trim()) {
            idx += 1;
            continue;
        }

        const fence = line.match(/^\s{0,3}(`{3,}|~{3,})(.*)$/);
        if (fence) {
            const closeRe = new RegExp(`^\\s{0,3}${fence[1][0]}{${fence[1].length},}\\s*$`);
            const code = [];
            for (idx += 1; idx < lines.length && !closeRe.test(lines[idx]); idx += 1) {
                code.push(lines[idx]);
            }
            if (idx < lines.length) idx += 1;
            blocks.push({
                type: 'code',
                lang: fence[2].trim().split(/\s+/)[0] || '',
                content: code.join('\n')
            });
            continue;
        }

        const heading = line.match(/^\s{0,3}(#{1,6})(?:\s+(.*?)|)$/);
        if (heading) {
            blocks.push({
                type: 'heading',
                level: heading[1].length,
                text: (heading[2] || '').replace(/\s+#+\s*$/, '').trim()
            });
            idx += 1;
            continue;
        }

        if (HR_RE.test(line)) {
            blocks.push({ type: 'hr' });
            idx += 1;
            continue;
        }

        if (/^\s{0,3}>\s?/.test(line)) {
            const quote = [];
            for (; idx < lines.length && /^\s{0,3}>\s?/.test(lines[idx]); idx += 1) {
                quote.push(lines[idx].replace(/^\s{0,3}>\s?/, ''));
            }
            blocks.push({ type: 'blockquote', blocks: parseBlocks(quote.join('\n'), depth + 1) });
            continue;
        }

        if (line.includes('|') && idx + 1 < lines.length) {
            const alignments = parseTableSeparator(lines[idx + 1]);
            const headers = alignments ? splitTableRow(line) : null;
            if (alignments && headers?.length === alignments.length) {
                const rows = [];
                for (
                    idx += 2;
                    idx < lines.length && lines[idx].trim() && lines[idx].includes('|') && !isBlockStart(lines, idx);
                    idx += 1
                ) {
                    const cells = splitTableRow(lines[idx]);
                    rows.push(alignments.map((_, col) => cells[col] ?? ''));
                }
                blocks.push({ type: 'table', headers, alignments, rows });
                continue;
            }
        }

        const list = matchListItem(line);
        if (list) {
            const { indent: base, ordered, start } = list;
            const items = [];
            const strip = base + 2;
            const stripRe = new RegExp(`^\\s{0,${strip}}`);
            while (idx < lines.length) {
                const match = matchListItem(lines[idx]);
                if (!match || match.indent > base + 1 || match.ordered !== ordered) break;
                const itemLines = [match.content];
                for (idx += 1; idx < lines.length;) {
                    const next = lines[idx];
                    if (!next.trim()) {
                        let lookahead = idx + 1;
                        while (lookahead < lines.length && !lines[lookahead].trim()) lookahead += 1;
                        if (lookahead >= lines.length) {
                            idx = lookahead;
                            break;
                        }
                        const afterIndent = lines[lookahead].match(/^(\s*)/)[1].length;
                        const afterMatch = matchListItem(lines[lookahead]);
                        if (afterIndent >= strip) {
                            itemLines.push('');
                            idx += 1;
                            continue;
                        }
                        if (afterMatch && afterMatch.indent <= base + 1 && afterMatch.ordered === ordered) {
                            idx = lookahead;
                        }
                        break;
                    }
                    const nextMatch = matchListItem(next);
                    const nextIndent = next.match(/^(\s*)/)[1].length;
                    if (
                        (nextMatch && nextMatch.indent <= base + 1)
                        || (!nextMatch && nextIndent < strip && isBlockStart(lines, idx))
                    ) {
                        break;
                    }
                    itemLines.push(next.replace(stripRe, ''));
                    idx += 1;
                }
                items.push(parseBlocks(itemLines.join('\n'), depth + 1));
            }
            blocks.push({ type: 'list', ordered, start, items });
            continue;
        }

        const paragraph = [line];
        for (idx += 1; idx < lines.length && lines[idx].trim() && !isBlockStart(lines, idx); idx += 1) {
            paragraph.push(lines[idx]);
        }
        blocks.push({ type: 'paragraph', text: paragraph.join('\n') });
    }
    return blocks;
}

function renderBlocks(blocks, prefix) {
    return blocks.map((block, idx) => {
        const key = `${prefix}-${idx}`;
        if (block.type === 'paragraph') {
            return <p key={key}><AgentMarkdownInline text={block.text} /></p>;
        }
        if (block.type === 'hr') {
            return <hr key={key} className="agent-md-hr" />;
        }
        if (block.type === 'code') {
            return (
                <pre key={key} className="agent-md-pre">
                    <code className={block.lang ? `language-${block.lang}` : undefined}>
                        {block.content}
                    </code>
                </pre>
            );
        }
        if (block.type === 'blockquote') {
            return (
                <blockquote key={key} className="agent-md-quote">
                    {renderBlocks(block.blocks, `${key}-q`)}
                </blockquote>
            );
        }
        if (block.type === 'heading') {
            const Tag = `h${Math.min(Math.max(block.level + 2, 3), 6)}`;
            return (
                <Tag key={key} className={`agent-md-heading is-level-${block.level}`}>
                    <AgentMarkdownInline text={block.text} />
                </Tag>
            );
        }
        if (block.type === 'list') {
            const Tag = block.ordered ? 'ol' : 'ul';
            return (
                <Tag key={key} start={block.ordered && block.start !== 1 ? block.start : undefined}>
                    {block.items.map((item, itemIndex) => (
                        <li key={`${key}-li-${itemIndex}`}>
                            {item.length === 1 && item[0].type === 'paragraph'
                                ? <AgentMarkdownInline text={item[0].text} />
                                : renderBlocks(item, `${key}-li-${itemIndex}`)}
                        </li>
                    ))}
                </Tag>
            );
        }
        if (block.type === 'table') {
            return (
                <div key={key} className="agent-md-table-wrap" tabIndex={0} role="region" aria-label="Markdown table">
                    <table>
                        <thead>
                            <tr>
                                {block.headers.map((header, col) => (
                                    <th
                                        key={col}
                                        style={block.alignments[col] ? { textAlign: block.alignments[col] } : undefined}
                                    >
                                        <AgentMarkdownInline text={header} />
                                    </th>
                                ))}
                            </tr>
                        </thead>
                        <tbody>
                            {block.rows.map((row, rowIndex) => (
                                <tr key={rowIndex}>
                                    {row.map((cell, col) => (
                                        <td
                                            key={col}
                                            style={block.alignments[col] ? { textAlign: block.alignments[col] } : undefined}
                                        >
                                            <AgentMarkdownInline text={cell} />
                                        </td>
                                    ))}
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            );
        }
        return null;
    });
}

export default function AgentMarkdown({ content, className = '' }) {
    const blocks = parseBlocks(content);
    if (!blocks.length) return null;
    return (
        <div className={['agent-md', className].filter(Boolean).join(' ')}>
            {renderBlocks(blocks, 'md')}
        </div>
    );
}
