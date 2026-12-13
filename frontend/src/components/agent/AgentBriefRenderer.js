import React from 'react';
import { Sparkles } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import AgentMarkdown, { AgentMarkdownInline } from './AgentMarkdown';
import { buildBriefFollowUps } from './proactiveSignals';

const MARKERS = ['①', '②', '③', '④'];
const SPLIT_REGEX = /(?=[①②③④])/u;
const PREFIX_BEFORE_MARKER = /^[ \t]*(?:(?:#{1,6}|[-*+]|\d+[.)])[ \t]+(?:\*\*[ \t]*)?|\*\*[ \t]*)(?=[①②③④])/gmu;

function stripHeadingSyntaxLength(text) {
    return text.replace(/[`*_~]/g, '').trim().length;
}

function cleanUnmatchedBold(text) {
    const trimmed = text.trim();
    if (trimmed.endsWith('**') && (trimmed.match(/\*\*/g) || []).length % 2 === 1) {
        return trimmed.slice(0, -2).trim();
    }
    return trimmed;
}

function stripLeadingMarker(text) {
    return String(text || '').replace(/^[①②③④]\s*/u, '').trim();
}

export function parseBriefSections(fullText) {
    const trimmed = String(fullText || '').trim();
    if (!trimmed) return null;
    const found = MARKERS.filter(marker => trimmed.includes(marker));
    if (found.length < 2) return null;

    const normalized = trimmed.replace(PREFIX_BEFORE_MARKER, '');
    const chunks = normalized.split(SPLIT_REGEX).map(part => part.trim()).filter(Boolean);
    const intro = [];
    const sections = [];
    for (let idx = 0; idx < chunks.length; idx += 1) {
        const chunk = chunks[idx];
        const marker = MARKERS.find(item => chunk.startsWith(item));
        if (!marker) {
            intro.push(chunk);
            continue;
        }
        const withoutMarker = chunk.slice(marker.length).trim();
        if (!stripHeadingSyntaxLength(withoutMarker) && chunks[idx + 1]?.startsWith(marker)) {
            continue;
        }
        const lines = withoutMarker.split(/\r?\n/);
        const firstLine = lines[0] || '';
        const colonIdx = firstLine.search(/[：:]/);
        let heading = '';
        let body = '';
        if (colonIdx > 0 && stripHeadingSyntaxLength(firstLine.slice(0, colonIdx)) <= 40) {
            let rawHeading = firstLine.slice(0, colonIdx).trim();
            let rawRest = firstLine.slice(colonIdx + 1).trim();
            const headingOddBold = (rawHeading.match(/\*\*/g) || []).length % 2 === 1;
            const restOddBold = (rawRest.match(/\*\*/g) || []).length % 2 === 1;
            if (headingOddBold && rawRest.startsWith('**')) {
                rawHeading = `${rawHeading}**`;
                rawRest = rawRest.slice(2).trim();
            } else if (!headingOddBold && restOddBold && rawRest.startsWith('**')) {
                rawRest = rawRest.slice(2).trim();
            }
            heading = stripLeadingMarker(cleanUnmatchedBold(rawHeading));
            body = [rawRest, ...lines.slice(1)].filter(Boolean).join('\n');
        } else if (lines.length > 1 && stripHeadingSyntaxLength(firstLine) <= 40) {
            heading = stripLeadingMarker(cleanUnmatchedBold(firstLine));
            body = lines.slice(1).join('\n').trim();
        } else {
            body = withoutMarker;
        }
        sections.push({ marker, heading, body });
    }
    return sections.length >= 2 ? { intro: intro.join('\n'), sections } : null;
}

export default function AgentBriefRenderer({
    turn,
    workbench,
    canFollowUp,
    onFollowUp
}) {
    const { t } = useLanguage();
    const sortedParts = Object.values(turn.parts).sort(
        (a, b) => a.output_index - b.output_index || a.content_index - b.content_index
    );
    const combinedText = sortedParts.map(part => part.text).join('\n').trim();
    const parsed = (turn.kind === 'cio_brief' || combinedText.includes('①'))
        ? parseBriefSections(combinedText)
        : null;
    const followUps = (turn.kind === 'cio_brief' && turn.status === 'completed' && canFollowUp)
        ? buildBriefFollowUps(workbench, t)
        : [];

    if (!parsed) {
        return (
            <>
                {sortedParts.map(part => (
                    <AgentMarkdown key={part.part_id} content={part.text} className="agent-text" />
                ))}
                {followUps.length > 0 && (
                    <div className="agent-followups">
                        <span className="agent-quick-title">{t('agent_followup_title')}</span>
                        <div className="agent-followup-list">
                            {followUps.map(item => (
                                <button key={item.id} type="button" className="agent-quick-chip" onClick={() => onFollowUp(item)}>
                                    <Sparkles size={13} aria-hidden="true" />
                                    <span>{item.label}</span>
                                </button>
                            ))}
                        </div>
                    </div>
                )}
            </>
        );
    }

    const fallbackTitles = {
        '①': stripLeadingMarker(t('agent_cio_pillar_1')),
        '②': stripLeadingMarker(t('agent_cio_pillar_2')),
        '③': stripLeadingMarker(t('agent_cio_pillar_3')),
        '④': stripLeadingMarker(t('agent_cio_pillar_4'))
    };

    return (
        <div className="ic-brief-cards" aria-label={t('agent_cio_brief_heading')}>
            {parsed.intro && <AgentMarkdown content={parsed.intro} className="agent-text ic-brief-intro" />}
            {parsed.sections.map((section, idx) => (
                <section key={`${section.marker}-${idx}`} className="ic-brief-card">
                    <header className="ic-brief-card-head">
                        <span className="ic-brief-num" aria-hidden="true">{section.marker}</span>
                        <h4>
                            <AgentMarkdownInline text={section.heading || fallbackTitles[section.marker] || section.marker} />
                        </h4>
                    </header>
                    {section.body && <AgentMarkdown content={section.body} className="agent-text" />}
                </section>
            ))}
            {followUps.length > 0 && (
                <div className="agent-followups">
                    <span className="agent-quick-title">{t('agent_followup_title')}</span>
                    <div className="agent-followup-list">
                        {followUps.map(item => (
                            <button key={item.id} type="button" className="agent-quick-chip" onClick={() => onFollowUp(item)}>
                                <Sparkles size={13} aria-hidden="true" />
                                <span>{item.label}</span>
                            </button>
                        ))}
                    </div>
                </div>
            )}
        </div>
    );
}
