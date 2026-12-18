import React, { useState } from 'react';

export function CodexMark() {
    return <svg width="19" height="19" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M5 5.5 11.5 12 5 18.5M13 18.5h6" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>;
}

export default function CodexTurnFooter({ turn, label, canEdit, onEdit }) {
    const [copyLabel, setCopyLabel] = useState('copyAnswer');
    const retry = ['failed', 'cancelled'].includes(turn.status) && turn.question;
    async function copy() {
        const reply = Object.values(turn.parts).sort((a, b) =>
            a.output_index - b.output_index || a.content_index - b.content_index
        ).map(part => part.text).join('\n');
        try {
            await navigator.clipboard.writeText(reply);
            setCopyLabel('copied');
        } catch {
            setCopyLabel('copyFailed');
        }
    }
    return <footer className="codex-turn-footer">
        <small className={`agent-turn-status is-${turn.status}`} role="status">
            {label(turn.status)}{turn.error && ' · ' + turn.error}
        </small>
        {turn.model && <span>{[turn.model, turn.effort].filter(Boolean).join(' · ')}</span>}
        {turn.tokens != null && <span title={label('lastTokens')}>{turn.tokens.toLocaleString()} tokens</span>}
        {turn.status === 'completed' && Object.keys(turn.parts).length > 0 &&
            <button type="button" onClick={copy}>{label(copyLabel)}</button>}
        {retry && <button type="button" disabled={!canEdit} onClick={onEdit}>{label('editRetry')}</button>}
    </footer>;
}
