import React from 'react';
import { Sparkles } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import { buildBriefFollowUps } from './proactiveSignals';

const MARKERS = ['①', '②', '③', '④'];
const SPLIT_REGEX = /(?=[①②③④])/u;

export function parseBriefSections(fullText) {
    const trimmed = String(fullText || '').trim();
    if (!trimmed) return null;
    const found = MARKERS.filter(marker => trimmed.includes(marker));
    if (found.length < 2) return null;

    const chunks = trimmed.split(SPLIT_REGEX).map(part => part.trim()).filter(Boolean);
    const intro = [];
    const sections = [];
    for (const chunk of chunks) {
        const marker = MARKERS.find(item => chunk.startsWith(item));
        if (!marker) {
            intro.push(chunk);
            continue;
        }
        const withoutMarker = chunk.slice(marker.length).trim();
        const lines = withoutMarker.split(/\r?\n/);
        const firstLine = lines[0] || '';
        const colonIdx = firstLine.search(/[：:]/);
        let heading = '';
        let body = '';
        if (colonIdx > 0 && colonIdx <= 36) {
            heading = firstLine.slice(0, colonIdx).trim();
            body = [firstLine.slice(colonIdx + 1).trim(), ...lines.slice(1)].filter(Boolean).join('\n');
        } else if (lines.length > 1 && firstLine.length <= 36) {
            heading = firstLine.trim();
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
                    <p className="agent-text" key={part.part_id}>{part.text}</p>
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
        '①': t('agent_cio_pillar_1'),
        '②': t('agent_cio_pillar_2'),
        '③': t('agent_cio_pillar_3'),
        '④': t('agent_cio_pillar_4')
    };

    return (
        <div className="ic-brief-cards" aria-label={t('agent_cio_brief_heading')}>
            {parsed.intro && <p className="agent-text ic-brief-intro">{parsed.intro}</p>}
            {parsed.sections.map((section, idx) => (
                <section key={`${section.marker}-${idx}`} className="ic-brief-card">
                    <header className="ic-brief-card-head">
                        <span className="ic-brief-num" aria-hidden="true">{section.marker}</span>
                        <h4>{section.heading || fallbackTitles[section.marker] || section.marker}</h4>
                    </header>
                    {section.body && <p className="agent-text">{section.body}</p>}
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
