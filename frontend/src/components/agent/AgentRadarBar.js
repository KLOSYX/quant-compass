import React from 'react';
import { AlertTriangle, FileText, Radar, Sparkles } from 'lucide-react';
import { useLanguage } from '../../LanguageContext';
import { buildCioBriefRequest, deriveProactiveSignals } from './proactiveSignals';

export default function AgentRadarBar({
    variant = 'home',
    workbench,
    hasBriefForCurrentPlan = false,
    onAskAgent
}) {
    const { t } = useLanguage();
    if (!onAskAgent) return null;

    if (variant === 'recommendation') {
        const trigger = buildCioBriefRequest(t);
        const pillars = [
            t('agent_cio_pillar_1'),
            t('agent_cio_pillar_2'),
            t('agent_cio_pillar_3'),
            t('agent_cio_pillar_4')
        ];
        return (
            <div className="ic-brief-banner" role="region" aria-label={t('agent_cio_brief_heading')}>
                <div className="ic-brief-banner-copy">
                    <div className="ic-brief-banner-head">
                        <span className="ic-brief-badge">
                            <FileText size={14} aria-hidden="true" />
                            {t('agent_cio_brief_kicker')}
                        </span>
                        <strong>{t('agent_cio_brief_heading')}</strong>
                    </div>
                    <p className="ic-brief-banner-desc">{t('agent_cio_brief_desc')}</p>
                    <ul className="ic-brief-pillars">
                        {pillars.map((pillar, idx) => (
                            <li key={idx}>{pillar}</li>
                        ))}
                    </ul>
                </div>
                <div className="ic-brief-banner-actions">
                    <button
                        type="button"
                        className="btn btn-primary ic-brief-cta"
                        onClick={() => onAskAgent(trigger)}
                    >
                        <Sparkles size={15} aria-hidden="true" />
                        <span>{t(hasBriefForCurrentPlan ? 'agent_cio_brief_view_btn' : 'agent_cio_brief_btn')}</span>
                    </button>
                </div>
            </div>
        );
    }

    const { signals } = deriveProactiveSignals(workbench, t);
    const visible = signals.slice(0, 2);
    if (visible.length === 0) return null;

    return (
        <section className="ledger-radar-strip" aria-label={t('agent_radar_section_title')}>
            <div className="ledger-radar-head">
                <span className="ledger-meta-label">
                    <Radar size={14} aria-hidden="true" />
                    {t('agent_radar_section_title')}
                </span>
                <span className="ledger-radar-note">{t('agent_radar_local_note')}</span>
            </div>
            <div className="ledger-radar-list">
                {visible.map(signal => (
                    <div key={signal.id} className={`ledger-radar-item is-${signal.severity}`}>
                        <div className="ledger-radar-text">
                            <strong>
                                {signal.severity === 'high' && <AlertTriangle size={14} aria-hidden="true" />}
                                {signal.title}
                            </strong>
                            <span>{signal.detail}</span>
                        </div>
                        <button
                            type="button"
                            className="btn btn-secondary ledger-radar-btn"
                            onClick={() => onAskAgent(signal)}
                        >
                            <Sparkles size={14} aria-hidden="true" />
                            <span>{signal.ctaLabel}</span>
                        </button>
                    </div>
                ))}
            </div>
        </section>
    );
}
