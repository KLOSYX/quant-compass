import React from 'react';
import { Sparkles } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import AgentMarkdown, { AgentMarkdownInline } from './AgentMarkdown';
import { buildBriefFollowUps } from './proactiveSignals';

const MARKERS = ['①', '②', '③', '④'];
const PREFIX_BEFORE_MARKER = /^[ \t]*(?:(?:#{1,6}|[-*+]|\d+[.)])[ \t]+(?:\*\*[ \t]*)?|\*\*[ \t]*)(?=[①②③④])/gmu;
const headingLen = text => text.replace(/[`*_~]/g, '').trim().length;
const stripMarker = text => String(text || '').replace(/^[①②③④]\s*/u, '').trim();
const cleanBold = text => {
    const s = text.trim();
    return s.endsWith('**') && (s.match(/\*\*/g) || []).length % 2 === 1 ? s.slice(0, -2).trim() : s;
};

export function parseBriefSections(fullText) {
    const trimmed = String(fullText || '').trim();
    if (!trimmed || MARKERS.filter(m => trimmed.includes(m)).length < 2) return null;

    const chunks = trimmed.replace(PREFIX_BEFORE_MARKER, '').split(/(?=[①②③④])/u).map(p => p.trim()).filter(Boolean);
    const intro = [];
    const sections = [];

    for (let i = 0; i < chunks.length; i += 1) {
        const chunk = chunks[i];
        const marker = MARKERS.find(m => chunk.startsWith(m));
        if (!marker) { intro.push(chunk); continue; }
        const rest = chunk.slice(marker.length).trim();
        if (!headingLen(rest) && chunks[i + 1]?.startsWith(marker)) continue;

        const [firstLine = '', ...tail] = rest.split(/\r?\n/);
        const colonIdx = firstLine.search(/[：:]/);
        let heading = '', body = '';
        if (colonIdx > 0 && headingLen(firstLine.slice(0, colonIdx)) <= 40) {
            let rawHead = firstLine.slice(0, colonIdx).trim();
            let rawRest = firstLine.slice(colonIdx + 1).trim();
            const headOdd = (rawHead.match(/\*\*/g) || []).length % 2 === 1;
            const restOdd = (rawRest.match(/\*\*/g) || []).length % 2 === 1;
            if (headOdd && rawRest.startsWith('**')) { rawHead += '**'; rawRest = rawRest.slice(2).trim(); }
            else if (!headOdd && restOdd && rawRest.startsWith('**')) { rawRest = rawRest.slice(2).trim(); }
            heading = stripMarker(cleanBold(rawHead));
            body = [rawRest, ...tail].filter(Boolean).join('\n');
        } else if (tail.length > 0 && headingLen(firstLine) <= 40) {
            heading = stripMarker(cleanBold(firstLine));
            body = tail.join('\n').trim();
        } else {
            body = rest;
        }
        sections.push({ marker, heading, body });
    }
    return sections.length >= 2 ? { intro: intro.join('\n'), sections } : null;
}

export default function AgentBriefRenderer({ turn, workbench, canFollowUp, onFollowUp }) {
    const { t } = useLanguage();
    const sortedParts = Object.values(turn.parts).sort((a, b) => a.output_index - b.output_index || a.content_index - b.content_index);
    const combinedText = sortedParts.map(p => p.text).join('\n').trim();
    const parsed = (turn.kind === 'cio_brief' || combinedText.includes('①')) ? parseBriefSections(combinedText) : null;
    const followUps = (turn.kind === 'cio_brief' && turn.status === 'completed' && canFollowUp)
        ? buildBriefFollowUps(workbench, t) : [];

    const followUpBlock = followUps.length > 0 && (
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
    );

    if (!parsed) {
        return <>
            {sortedParts.map(part => <AgentMarkdown key={part.part_id} content={part.text} className="agent-text" />)}
            {followUpBlock}
        </>;
    }

    const fallbacks = Object.fromEntries(MARKERS.map((m, idx) => [m, stripMarker(t(`agent_cio_pillar_${idx + 1}`))]));
    return (
        <div className="ic-brief-cards" aria-label={t('agent_cio_brief_heading')}>
            {parsed.intro && <AgentMarkdown content={parsed.intro} className="agent-text ic-brief-intro" />}
            {parsed.sections.map((section, idx) => (
                <section key={`${section.marker}-${idx}`} className="ic-brief-card">
                    <header className="ic-brief-card-head">
                        <span className="ic-brief-num" aria-hidden="true">{section.marker}</span>
                        <h4><AgentMarkdownInline text={section.heading || fallbacks[section.marker] || section.marker} /></h4>
                    </header>
                    {section.body && <AgentMarkdown content={section.body} className="agent-text" />}
                </section>
            ))}
            {followUpBlock}
        </div>
    );
}
