import React from 'react';

const ESCAPABLE_PUNCTUATION = /^\\([\\`*_~[\]()#+\-.!|>])/;
const SAFE_URL_SCHEME = /^(https?:\/\/|mailto:)/i;
const SAFE_RELATIVE_URL = /^(\/(?![/\\])|\.\/|\.\.\/|#)/;
const MAX_INLINE_DEPTH = 12;
const MAX_BLOCK_DEPTH = 12;

function isWordChar(ch) {
    return Boolean(ch && /[A-Za-z0-9_]/.test(ch));
}

function isWhitespace(ch) {
    return !ch || /\s/.test(ch);
}

function hasControlChar(str) {
    for (let i = 0; i < str.length; i += 1) {
        const code = str.charCodeAt(i);
        if (code < 32 || code === 127) return true;
    }
    return false;
}

function isSafeUrl(rawUrl) {
    const trimmed = String(rawUrl || '').trim();
    if (!trimmed || hasControlChar(trimmed)) return false;
    return SAFE_URL_SCHEME.test(trimmed) || SAFE_RELATIVE_URL.test(trimmed);
}

function stripOptionalTitle(rawTarget) {
    const trimmed = rawTarget.trim();
    const angleMatch = trimmed.match(/^<([^>\s]+)>\s*(?:(["'])(?:\\.|[^\\])*\2)?$/);
    if (angleMatch) return angleMatch[1];
    const titledMatch = trimmed.match(/^(\S+?)\s+(?:(["'])(?:\\.|[^\\])*\2|\([^)]*\))$/);
    return titledMatch ? titledMatch[1] : trimmed;
}

function skipCodeSpan(text, startIndex) {
    let ticks = 0;
    while (text[startIndex + ticks] === '`') ticks += 1;
    if (ticks === 0) return -1;
    let pos = startIndex + ticks;
    while (pos < text.length) {
        if (text[pos] === '`') {
            let run = 0;
            while (text[pos + run] === '`') run += 1;
            if (run === ticks) return pos + run;
            pos += run;
            continue;
        }
        pos += 1;
    }
    return -1;
}

function findBalancedLinkEnd(text, openParenIndex) {
    let depth = 0;
    for (let i = openParenIndex; i < text.length; i += 1) {
        const ch = text[i];
        if (ch === '\\' && i + 1 < text.length) {
            i += 1;
            continue;
        }
        if (ch === '(') depth += 1;
        else if (ch === ')') {
            depth -= 1;
            if (depth === 0) return i;
        }
    }
    return -1;
}

function findClosingDelimiter(text, fromIndex, marker, options = {}) {
    const { allowInnerTrailingSpace = false, requireWordBoundary = false, singleChar = false } = options;
    let i = fromIndex;
    while (i < text.length) {
        if (text[i] === '\\' && i + 1 < text.length) {
            i += 2;
            continue;
        }
        if (text[i] === '`') {
            const afterCode = skipCodeSpan(text, i);
            if (afterCode !== -1) {
                i = afterCode;
                continue;
            }
        }
        if (text.startsWith(marker, i)) {
            if (singleChar && text.startsWith(marker + marker, i)) {
                i += 2;
                continue;
            }
            const prevChar = i > 0 ? text[i - 1] : '';
            const nextChar = text[i + marker.length] || '';
            if (marker === '**' && nextChar === '*' && text[i + 3] !== '*') {
                const innerSlice = text.slice(fromIndex, i).replace(/\*\*/g, '');
                if ((innerSlice.match(/\*/g) || []).length % 2 === 1) {
                    i += 1;
                    continue;
                }
            }
            const spaceBeforeOk = allowInnerTrailingSpace || !isWhitespace(prevChar);
            const boundaryOk = !requireWordBoundary || !isWordChar(nextChar);
            if (spaceBeforeOk && boundaryOk && text.slice(fromIndex, i).trim().length > 0) {
                return i;
            }
        }
        i += 1;
    }
    return -1;
}

function parseLinkAt(text, startIndex) {
    if (text[startIndex] !== '[') return null;
    let i = startIndex + 1;
    while (i < text.length) {
        if (text[i] === '\\' && i + 1 < text.length) {
            i += 2;
            continue;
        }
        if (text[i] === '`') {
            const afterCode = skipCodeSpan(text, i);
            if (afterCode !== -1) {
                i = afterCode;
                continue;
            }
        }
        if (text[i] === '[' && text[i - 1] !== '\\') return null;
        if (text[i] === ']') break;
        i += 1;
    }
    if (i >= text.length || text[i] !== ']' || text[i + 1] !== '(') return null;
    const closeParen = findBalancedLinkEnd(text, i + 1);
    if (closeParen === -1) return null;
    const label = text.slice(startIndex + 1, i);
    const rawTarget = text.slice(i + 2, closeParen);
    const url = stripOptionalTitle(rawTarget);
    if (!label || !isSafeUrl(url)) return null;
    const external = /^https?:/i.test(url);
    return { label, url, external, nextIndex: closeParen + 1 };
}

function parseInlineNodes(text, keyPrefix, depth = 0) {
    if (!text) return [];
    if (depth > MAX_INLINE_DEPTH) return [text];

    const nodes = [];
    let buffer = '';
    let idx = 0;

    const flush = () => {
        if (buffer) {
            nodes.push(buffer);
            buffer = '';
        }
    };

    const tryWrap = (marker, Tag, options = {}) => {
        const afterOpen = text[idx + marker.length] || '';
        if (!options.allowInnerLeadingSpace && isWhitespace(afterOpen)) return false;
        if (options.requireWordBoundary && isWordChar(idx > 0 ? text[idx - 1] : '')) return false;
        const closeIdx = findClosingDelimiter(text, idx + marker.length, marker, options);
        if (closeIdx === -1) return false;
        flush();
        const inner = text.slice(idx + marker.length, closeIdx);
        nodes.push(
            <Tag key={`${keyPrefix}-${nodes.length}`}>
                {parseInlineNodes(inner, `${keyPrefix}-${nodes.length}`, depth + 1)}
            </Tag>
        );
        idx = closeIdx + marker.length;
        return true;
    };

    while (idx < text.length) {
        const ch = text[idx];

        if (ch === '\\') {
            const esc = text.slice(idx).match(ESCAPABLE_PUNCTUATION);
            if (esc) {
                buffer += esc[1];
                idx += 2;
                continue;
            }
        }

        if (ch === '`') {
            const afterCode = skipCodeSpan(text, idx);
            if (afterCode !== -1) {
                let tickLen = 0;
                while (text[idx + tickLen] === '`') tickLen += 1;
                let code = text.slice(idx + tickLen, afterCode - tickLen);
                if (code.length >= 2 && code.startsWith(' ') && code.endsWith(' ') && /\S/.test(code)) {
                    code = code.slice(1, -1);
                }
                flush();
                nodes.push(<code key={`${keyPrefix}-c-${nodes.length}`}>{code}</code>);
                idx = afterCode;
                continue;
            }
        }

        if (ch === '[') {
            const link = parseLinkAt(text, idx);
            if (link) {
                flush();
                nodes.push(
                    <a
                        key={`${keyPrefix}-a-${nodes.length}`}
                        href={link.url}
                        target={link.external ? '_blank' : undefined}
                        rel={link.external ? 'noopener noreferrer' : undefined}
                    >
                        {parseInlineNodes(link.label, `${keyPrefix}-a-${nodes.length}`, depth + 1)}
                    </a>
                );
                idx = link.nextIndex;
                continue;
            }
        }

        if (text.startsWith('***', idx)) {
            const closeIdx = findClosingDelimiter(text, idx + 3, '***', { allowInnerTrailingSpace: true });
            if (closeIdx !== -1 && !isWhitespace(text[idx + 3])) {
                flush();
                const inner = text.slice(idx + 3, closeIdx);
                nodes.push(
                    <strong key={`${keyPrefix}-bi-${nodes.length}`}>
                        <em>{parseInlineNodes(inner, `${keyPrefix}-bi-${nodes.length}`, depth + 1)}</em>
                    </strong>
                );
                idx = closeIdx + 3;
                continue;
            }
        }

        if (text.startsWith('**', idx) && tryWrap('**', 'strong', { allowInnerLeadingSpace: true, allowInnerTrailingSpace: true })) {
            continue;
        }
        if (text.startsWith('__', idx) && tryWrap('__', 'strong', { requireWordBoundary: true, allowInnerTrailingSpace: true })) {
            continue;
        }
        if (text.startsWith('~~', idx) && tryWrap('~~', 'del', { allowInnerTrailingSpace: true })) {
            continue;
        }
        if (ch === '*' && !text.startsWith('**', idx) && tryWrap('*', 'em', { singleChar: true })) {
            continue;
        }
        if (ch === '_' && !text.startsWith('__', idx) && tryWrap('_', 'em', { singleChar: true, requireWordBoundary: true })) {
            continue;
        }

        buffer += ch;
        idx += 1;
    }

    flush();
    return nodes;
}

export function AgentMarkdownInline({ text }) {
    const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
    return lines.map((line, index) => {
        const cleaned = line.replace(/(?: {2,}|\\)$/, '');
        return (
            <React.Fragment key={index}>
                {index > 0 && <br />}
                {parseInlineNodes(cleaned, `ln-${index}`)}
            </React.Fragment>
        );
    });
}

function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
    if (trimmed.endsWith('|') && !trimmed.endsWith('\\|')) trimmed = trimmed.slice(0, -1);

    const cells = [];
    let current = '';
    for (let i = 0; i < trimmed.length; i += 1) {
        const ch = trimmed[i];
        if (ch === '\\' && trimmed[i + 1] === '|') {
            current += '|';
            i += 1;
            continue;
        }
        if (ch === '`') {
            const afterCode = skipCodeSpan(trimmed, i);
            if (afterCode !== -1) {
                current += trimmed.slice(i, afterCode);
                i = afterCode - 1;
                continue;
            }
        }
        if (ch === '|') {
            cells.push(current.trim());
            current = '';
            continue;
        }
        current += ch;
    }
    cells.push(current.trim());
    return cells;
}

function parseTableSeparator(line) {
    if (!line || !line.includes('-')) return null;
    const cells = splitTableRow(line);
    if (cells.length === 0 || (!line.includes('|') && cells.length < 2)) return null;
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

function matchListMarker(line) {
    const ul = line.match(/^(\s*)([-*+])\s+(.*)$/);
    if (ul) return { indent: ul[1].length, ordered: false, start: 1, content: ul[3] };
    const ol = line.match(/^(\s*)(\d{1,9})([.)])\s+(.*)$/);
    if (ol) return { indent: ol[1].length, ordered: true, start: Number(ol[2]), content: ol[4] };
    return null;
}

function isHorizontalRule(line) {
    return /^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})\s*$/.test(line);
}

function isBlockStart(lines, index) {
    const line = lines[index];
    if (!line || /^\s*$/.test(line)) return false;
    if (/^\s{0,3}(`{3,}|~{3,})/.test(line)) return true;
    if (/^\s{0,3}#{1,6}(?:\s+|$)/.test(line)) return true;
    if (isHorizontalRule(line)) return true;
    if (/^\s{0,3}>\s?/.test(line)) return true;
    if (matchListMarker(line)) return true;
    if (line.includes('|') && index + 1 < lines.length && parseTableSeparator(lines[index + 1])) return true;
    return false;
}

function parseBlocks(markdown, depth = 0) {
    const normalized = String(markdown || '').replace(/\r\n?/g, '\n');
    if (depth >= MAX_BLOCK_DEPTH) {
        const fallback = normalized.trim();
        return fallback ? [{ type: 'paragraph', text: fallback }] : [];
    }
    const lines = normalized.split('\n');
    const blocks = [];
    let i = 0;

    while (i < lines.length) {
        const line = lines[i];
        if (/^\s*$/.test(line)) {
            i += 1;
            continue;
        }

        const fenceMatch = line.match(/^\s{0,3}(`{3,}|~{3,})(.*)$/);
        if (fenceMatch) {
            const fenceChar = fenceMatch[1][0];
            const fenceLen = fenceMatch[1].length;
            const lang = fenceMatch[2].trim().split(/\s+/)[0] || '';
            const closeRe = new RegExp(`^\\s{0,3}${fenceChar}{${fenceLen},}\\s*$`);
            const codeLines = [];
            i += 1;
            while (i < lines.length && !closeRe.test(lines[i])) {
                codeLines.push(lines[i]);
                i += 1;
            }
            if (i < lines.length && closeRe.test(lines[i])) i += 1;
            blocks.push({ type: 'code', lang, content: codeLines.join('\n') });
            continue;
        }

        const headingMatch = line.match(/^\s{0,3}(#{1,6})(?:\s+(.*?)|)$/);
        if (headingMatch) {
            const level = headingMatch[1].length;
            const text = (headingMatch[2] || '').replace(/\s+#+\s*$/, '').trim();
            blocks.push({ type: 'heading', level, text });
            i += 1;
            continue;
        }

        if (isHorizontalRule(line)) {
            blocks.push({ type: 'hr' });
            i += 1;
            continue;
        }

        if (/^\s{0,3}>\s?/.test(line)) {
            const quoteLines = [];
            while (i < lines.length && /^\s{0,3}>\s?/.test(lines[i])) {
                quoteLines.push(lines[i].replace(/^\s{0,3}>\s?/, ''));
                i += 1;
            }
            blocks.push({ type: 'blockquote', blocks: parseBlocks(quoteLines.join('\n'), depth + 1) });
            continue;
        }

        if (line.includes('|') && i + 1 < lines.length) {
            const alignments = parseTableSeparator(lines[i + 1]);
            const headers = alignments ? splitTableRow(line) : null;
            if (alignments && headers && headers.length === alignments.length) {
                const rows = [];
                i += 2;
                while (i < lines.length && !/^\s*$/.test(lines[i]) && lines[i].includes('|') && !isBlockStart(lines, i)) {
                    const cells = splitTableRow(lines[i]);
                    rows.push(alignments.map((_, colIdx) => cells[colIdx] ?? ''));
                    i += 1;
                }
                blocks.push({ type: 'table', headers, alignments, rows });
                continue;
            }
        }

        const listStart = matchListMarker(line);
        if (listStart) {
            const baseIndent = listStart.indent;
            const ordered = listStart.ordered;
            const start = listStart.start;
            const items = [];

            while (i < lines.length) {
                const marker = matchListMarker(lines[i]);
                if (!marker || marker.indent > baseIndent + 1 || marker.ordered !== ordered) break;
                const itemLines = [marker.content];
                const childStrip = baseIndent + 2;
                i += 1;

                while (i < lines.length) {
                    const next = lines[i];
                    if (/^\s*$/.test(next)) {
                        let lookahead = i + 1;
                        while (lookahead < lines.length && /^\s*$/.test(lines[lookahead])) lookahead += 1;
                        if (lookahead >= lines.length) {
                            i = lookahead;
                            break;
                        }
                        const afterBlank = lines[lookahead];
                        const afterIndent = afterBlank.match(/^(\s*)/)[1].length;
                        const nextMarker = matchListMarker(afterBlank);
                        if (afterIndent >= childStrip) {
                            itemLines.push('');
                            i += 1;
                            continue;
                        }
                        if (nextMarker && nextMarker.indent <= baseIndent + 1 && nextMarker.ordered === ordered) {
                            i = lookahead;
                        }
                        break;
                    }

                    const nextMarker = matchListMarker(next);
                    const nextIndent = next.match(/^(\s*)/)[1].length;
                    if (nextMarker && nextMarker.indent <= baseIndent + 1) break;
                    if (!nextMarker && nextIndent < childStrip && isBlockStart(lines, i)) break;

                    itemLines.push(next.replace(new RegExp(`^\\s{0,${childStrip}}`), ''));
                    i += 1;
                }

                const parsedItem = parseBlocks(itemLines.join('\n'), depth + 1);
                items.push(parsedItem);
            }

            blocks.push({ type: 'list', ordered, start, items });
            continue;
        }

        const paraLines = [line];
        i += 1;
        while (i < lines.length && !/^\s*$/.test(lines[i]) && !isBlockStart(lines, i)) {
            paraLines.push(lines[i]);
            i += 1;
        }
        blocks.push({ type: 'paragraph', text: paraLines.join('\n') });
    }

    return blocks;
}

function renderBlocks(blocks, keyPrefix) {
    return blocks.map((block, index) => {
        const key = `${keyPrefix}-${index}`;
        switch (block.type) {
            case 'paragraph':
                return <p key={key}><AgentMarkdownInline text={block.text} /></p>;
            case 'heading': {
                const HeadingTag = `h${Math.min(Math.max(block.level + 2, 3), 6)}`;
                return (
                    <HeadingTag key={key} className={`agent-md-heading is-level-${block.level}`}>
                        <AgentMarkdownInline text={block.text} />
                    </HeadingTag>
                );
            }
            case 'code':
                return (
                    <pre key={key} className="agent-md-pre">
                        <code className={block.lang ? `language-${block.lang}` : undefined}>{block.content}</code>
                    </pre>
                );
            case 'hr':
                return <hr key={key} className="agent-md-hr" />;
            case 'blockquote':
                return (
                    <blockquote key={key} className="agent-md-quote">
                        {renderBlocks(block.blocks, `${key}-q`)}
                    </blockquote>
                );
            case 'list': {
                const ListTag = block.ordered ? 'ol' : 'ul';
                return (
                    <ListTag key={key} start={block.ordered && block.start !== 1 ? block.start : undefined}>
                        {block.items.map((itemBlocks, itemIdx) => {
                            const singleParagraph = itemBlocks.length === 1 && itemBlocks[0].type === 'paragraph';
                            return (
                                <li key={`${key}-li-${itemIdx}`}>
                                    {singleParagraph
                                        ? <AgentMarkdownInline text={itemBlocks[0].text} />
                                        : renderBlocks(itemBlocks, `${key}-li-${itemIdx}`)}
                                </li>
                            );
                        })}
                    </ListTag>
                );
            }
            case 'table':
                return (
                    <div key={key} className="agent-md-table-wrap" tabIndex={0} role="region" aria-label="Markdown table">
                        <table>
                            <thead>
                                <tr>
                                    {block.headers.map((header, colIdx) => (
                                        <th key={colIdx} style={block.alignments[colIdx] ? { textAlign: block.alignments[colIdx] } : undefined}>
                                            <AgentMarkdownInline text={header} />
                                        </th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {block.rows.map((row, rowIdx) => (
                                    <tr key={rowIdx}>
                                        {row.map((cell, colIdx) => (
                                            <td key={colIdx} style={block.alignments[colIdx] ? { textAlign: block.alignments[colIdx] } : undefined}>
                                                <AgentMarkdownInline text={cell} />
                                            </td>
                                        ))}
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                );
            default:
                return null;
        }
    });
}

export default function AgentMarkdown({ content, className = '' }) {
    const blocks = parseBlocks(content);
    if (blocks.length === 0) return null;
    const classes = ['agent-md', className].filter(Boolean).join(' ');
    return <div className={classes}>{renderBlocks(blocks, 'md')}</div>;
}
