import React from 'react';
import { ArrowLeft, Check } from 'lucide-react';
import { useLanguage } from '../LanguageContext';
import { chartPalette, formatPercentValue } from '../portfolioViewUtils';
import { useStepDirection, useStepScrollReset } from '../utils/viewTransition';

export function AllocationBar({ slices, compact = false, digits = 1, trackClass = 'category-bar-track', legendClass = 'category-bar-legend' }) {
    return (
        <>
            <div className={trackClass} aria-hidden="true">
                {slices.map((slice, index) => (
                    <span
                        key={slice.key}
                        style={{
                            width: formatPercentValue(slice.weight, 4),
                            backgroundColor: chartPalette[index % chartPalette.length]
                        }}
                    />
                ))}
            </div>
            <ul className={`${legendClass}${compact ? ' compact' : ''}`}>
                {slices.map((slice, index) => (
                    <li key={slice.key}>
                        <span className="legend-swatch" style={{ backgroundColor: chartPalette[index % chartPalette.length] }} />
                        <span>{slice.label}</span>
                        <strong>{formatPercentValue(slice.weight, digits)}</strong>
                    </li>
                ))}
            </ul>
        </>
    );
}

export function LoadingPanel({ label }) {
    return (
        <div className="loading-panel" role="progressbar" aria-label={label}>
            <span>{label}</span>
            <div aria-hidden="true"><i /><i /><i /></div>
        </div>
    );
}

export function WizardShell({
    headingId,
    titleKey,
    steps,
    activeStep,
    stageKey,
    stepForDir,
    isStepDone,
    isStepDisabled,
    onStep,
    onBackHome,
    error,
    children
}) {
    const { t } = useLanguage();
    const stepDir = useStepDirection(stepForDir ?? activeStep);
    useStepScrollReset(activeStep);

    return (
        <section className="wizard-shell" aria-labelledby={headingId}>
            <div className="wizard-top-bar">
                <button type="button" className="text-link-btn" onClick={onBackHome}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    {t('nav_back_home')}
                </button>
            </div>

            <div className="wizard-header">
                <h2 id={headingId}>{t(titleKey)}</h2>
                <nav className="wizard-stepper" aria-label={t(titleKey)}>
                    <ol>
                        {steps.map(([step, labelKey]) => {
                            const active = activeStep === step;
                            const done = isStepDone(step, active);
                            return (
                                <li key={step}>
                                    <button
                                        type="button"
                                        className={`stepper-btn${active ? ' is-active' : ''}${done ? ' is-done' : ''}`}
                                        aria-current={active ? 'step' : undefined}
                                        disabled={isStepDisabled(step)}
                                        onClick={() => onStep(step)}
                                    >
                                        <span className="stepper-dot" aria-hidden="true">
                                            {done ? <Check size={13} aria-hidden="true" /> : step}
                                        </span>
                                        <span>{t(labelKey)}</span>
                                    </button>
                                </li>
                            );
                        })}
                    </ol>
                </nav>
            </div>

            {error && <div role="alert" className="inline-alert inline-alert-danger">{error}</div>}

            <div key={stageKey ?? activeStep} className={`wizard-step-stage is-step-${stepDir}`}>
                {children}
            </div>
        </section>
    );
}
