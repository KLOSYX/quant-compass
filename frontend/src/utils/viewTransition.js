import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';

const VIEW_DEPTH = {
    home: 0,
    monthly: 1,
    goal: 1,
    research: 1
};

let activeTransitionSeq = 0;

export function useStepDirection(step) {
    const [state, setState] = useState({ current: step, prev: step });
    if (state.current !== step) {
        setState({ current: step, prev: state.current });
    }
    if (state.current > state.prev) return 'forward';
    if (state.current < state.prev) return 'backward';
    return 'none';
}

export function useStepScrollReset(step) {
    const prevStepRef = useRef(step);
    useEffect(() => {
        if (prevStepRef.current !== step) {
            prevStepRef.current = step;
            if (typeof window !== 'undefined' && window.scrollY > 120) {
                try {
                    window.scrollTo?.({ top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
                } catch {
                    // Ignore unimplemented scrollTo in test environments.
                }
            }
        }
    }, [step]);
}

export function prefersReducedMotion() {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
        return false;
    }
    return Boolean(window.matchMedia('(prefers-reduced-motion: reduce)')?.matches);
}

export function supportsViewTransitions() {
    return typeof document !== 'undefined' && typeof document.startViewTransition === 'function';
}

export function getViewDirection(fromView, toView) {
    if (!fromView || !toView || fromView === toView) return 'none';
    const fromDepth = VIEW_DEPTH[fromView] ?? 1;
    const toDepth = VIEW_DEPTH[toView] ?? 1;
    if (toDepth > fromDepth) return 'forward';
    if (toDepth < fromDepth) return 'backward';
    return 'lateral';
}

export function focusMainAfterViewChange() {
    if (typeof document === 'undefined') return;
    if (typeof window !== 'undefined' && window.scrollY > 0) {
        try {
            window.scrollTo?.({ top: 0, behavior: 'auto' });
        } catch {
            // Ignore unimplemented scrollTo in test environments.
        }
    }
    const main = document.getElementById('main-content');
    if (!main) return;
    const active = document.activeElement;
    const stage = document.querySelector('.workbench-stage');
    if (!active || active === document.body || stage?.contains(active)) {
        main.focus({ preventScroll: true });
    }
}

export function runViewTransition({
    update,
    scope = 'page',
    type = 'forward',
    onAfterDomUpdate,
    onFinished
}) {
    if (prefersReducedMotion() || !supportsViewTransitions() || type === 'none') {
        update();
        onAfterDomUpdate?.();
        onFinished?.();
        return false;
    }

    const seq = ++activeTransitionSeq;
    const root = document.documentElement;
    root.dataset.vtScope = scope;
    root.dataset.vt = type;

    const cleanup = () => {
        if (activeTransitionSeq === seq) {
            delete root.dataset.vt;
            delete root.dataset.vtScope;
        }
        onFinished?.();
    };

    try {
        const transition = document.startViewTransition(() => {
            flushSync(() => {
                update();
            });
            onAfterDomUpdate?.();
        });
        Promise.resolve(transition?.finished).catch(() => {}).finally(cleanup);
        return true;
    } catch {
        cleanup();
        update();
        onAfterDomUpdate?.();
        return false;
    }
}

export function navigateWithViewTransition({
    currentView,
    nextView,
    setNavTransition,
    setView,
    afterUpdate
}) {
    if (nextView === currentView) {
        afterUpdate?.();
        return;
    }
    const direction = getViewDirection(currentView, nextView);
    const mode = (!prefersReducedMotion() && supportsViewTransitions() && direction !== 'none')
        ? 'vt'
        : 'fallback';
    runViewTransition({
        scope: 'page',
        type: direction,
        update: () => {
            setNavTransition({ mode, direction });
            setView(nextView);
            afterUpdate?.();
        },
        onAfterDomUpdate: focusMainAfterViewChange
    });
}

