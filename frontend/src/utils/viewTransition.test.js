import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from '../App';
import { LanguageProvider } from '../LanguageContext';
import {
    focusMainAfterViewChange,
    getViewDirection,
    prefersReducedMotion,
    runViewTransition
} from './viewTransition';

const originalMatchMedia = window.matchMedia;

beforeEach(() => {
    localStorage.clear();
    delete document.documentElement.dataset.vt;
    delete document.documentElement.dataset.vtScope;
    delete document.startViewTransition;
    window.matchMedia = originalMatchMedia;
    jest.restoreAllMocks();
});

test('getViewDirection computes forward, backward, lateral, and none', () => {
    expect(getViewDirection('home', 'monthly')).toBe('forward');
    expect(getViewDirection('home', 'goal')).toBe('forward');
    expect(getViewDirection('home', 'research')).toBe('forward');
    expect(getViewDirection('monthly', 'home')).toBe('backward');
    expect(getViewDirection('goal', 'home')).toBe('backward');
    expect(getViewDirection('research', 'home')).toBe('backward');
    expect(getViewDirection('goal', 'monthly')).toBe('lateral');
    expect(getViewDirection('monthly', 'research')).toBe('lateral');
    expect(getViewDirection('home', 'home')).toBe('none');
});

test('runViewTransition falls back synchronously when View Transitions API is unavailable', () => {
    const update = jest.fn();
    const after = jest.fn();
    const finished = jest.fn();

    const started = runViewTransition({
        scope: 'page',
        type: 'forward',
        update,
        onAfterDomUpdate: after,
        onFinished: finished
    });

    expect(started).toBe(false);
    expect(update).toHaveBeenCalledTimes(1);
    expect(after).toHaveBeenCalledTimes(1);
    expect(finished).toHaveBeenCalledTimes(1);
    expect(document.documentElement.dataset.vt).toBeUndefined();
});

test('runViewTransition skips startViewTransition when prefers-reduced-motion is reduce', () => {
    window.matchMedia = jest.fn().mockImplementation(query => ({
        matches: query.includes('reduce'),
        media: query,
        addEventListener: jest.fn(),
        removeEventListener: jest.fn()
    }));
    const startMock = jest.fn();
    document.startViewTransition = startMock;

    expect(prefersReducedMotion()).toBe(true);
    const update = jest.fn();
    const started = runViewTransition({ scope: 'page', type: 'forward', update });

    expect(started).toBe(false);
    expect(startMock).not.toHaveBeenCalled();
    expect(update).toHaveBeenCalledTimes(1);
});

test('runViewTransition sets scoped attributes, invokes startViewTransition, and cleans up safely across concurrent calls', async () => {
    window.matchMedia = jest.fn().mockReturnValue({ matches: false });
    let resolveFirst;
    let resolveSecond;
    const firstFinished = new Promise(resolve => { resolveFirst = resolve; });
    const secondFinished = new Promise(resolve => { resolveSecond = resolve; });

    document.startViewTransition = jest
        .fn()
        .mockImplementationOnce(cb => {
            cb();
            return { finished: firstFinished };
        })
        .mockImplementationOnce(cb => {
            cb();
            return { finished: secondFinished };
        });

    const firstUpdate = jest.fn();
    const secondUpdate = jest.fn();

    expect(runViewTransition({ scope: 'page', type: 'forward', update: firstUpdate })).toBe(true);
    expect(document.documentElement.dataset.vtScope).toBe('page');
    expect(document.documentElement.dataset.vt).toBe('forward');
    expect(firstUpdate).toHaveBeenCalledTimes(1);

    // Concurrent second transition overrides scope/type; resolving first must NOT wipe second's attributes.
    expect(runViewTransition({ scope: 'drawer', type: 'drawer-close', update: secondUpdate })).toBe(true);
    expect(document.documentElement.dataset.vtScope).toBe('drawer');
    expect(document.documentElement.dataset.vt).toBe('drawer-close');

    await act(async () => {
        resolveFirst();
        await firstFinished;
    });
    expect(document.documentElement.dataset.vtScope).toBe('drawer');
    expect(document.documentElement.dataset.vt).toBe('drawer-close');

    await act(async () => {
        resolveSecond();
        await secondFinished;
    });
    expect(document.documentElement.dataset.vtScope).toBeUndefined();
    expect(document.documentElement.dataset.vt).toBeUndefined();
});

test('App applies directional fallback stage classes and directional wizard step classes', async () => {
    localStorage.setItem('fundCodes', JSON.stringify(['A']));
    localStorage.setItem('fundNames', JSON.stringify({ A: '稳健债基' }));
    localStorage.setItem('confirmedTarget', JSON.stringify({ weights: { A: 1 } }));

    const { container } = render(<LanguageProvider><App /></LanguageProvider>);

    expect(container.querySelector('.workbench-stage')).toHaveClass('is-stage-initial');

    fireEvent.click(screen.getByRole('button', { name: '进入本月定投' }));
    expect(container.querySelector('.workbench-stage')).toHaveClass('is-fallback-forward');
    expect(container.querySelector('.wizard-step-stage')).toHaveClass('is-step-none');

    fireEvent.click(screen.getByRole('button', { name: '下一步：核对持仓' }));
    expect(container.querySelector('.wizard-step-stage')).toHaveClass('is-step-forward');

    fireEvent.click(screen.getByRole('button', { name: '上一步' }));
    expect(container.querySelector('.wizard-step-stage')).toHaveClass('is-step-backward');

    fireEvent.click(screen.getByRole('button', { name: '返回首页' }));
    await waitFor(() => {
        expect(container.querySelector('.workbench-stage')).toHaveClass('is-fallback-backward');
    });

    // Lateral transition: home -> goal -> research
    fireEvent.click(screen.getByRole('button', { name: '管理目标与基金池' }));
    expect(container.querySelector('.workbench-stage')).toHaveClass('is-fallback-forward');
    fireEvent.click(screen.getByRole('button', { name: '历史回测与研究' }));
    expect(container.querySelector('.workbench-stage')).toHaveClass('is-fallback-lateral');
});

test('runViewTransition handles synchronous throws and rejected finished promises gracefully', async () => {
    window.matchMedia = jest.fn().mockReturnValue({ matches: false });
    document.startViewTransition = jest.fn().mockImplementation(() => {
        throw new Error('Transition aborted');
    });

    const update = jest.fn();
    const after = jest.fn();
    expect(runViewTransition({ scope: 'page', type: 'forward', update, onAfterDomUpdate: after })).toBe(false);
    expect(update).toHaveBeenCalledTimes(1);
    expect(after).toHaveBeenCalledTimes(1);
    expect(document.documentElement.dataset.vt).toBeUndefined();
    expect(document.documentElement.dataset.vtScope).toBeUndefined();

    document.startViewTransition = jest.fn().mockImplementation(cb => {
        cb();
        return { finished: Promise.reject(new Error('Skipped')) };
    });
    const finished = jest.fn();
    expect(runViewTransition({ scope: 'modal', type: 'modal-close', update: jest.fn(), onFinished: finished })).toBe(true);
    await waitFor(() => expect(finished).toHaveBeenCalledTimes(1));
    expect(document.documentElement.dataset.vt).toBeUndefined();
    expect(document.documentElement.dataset.vtScope).toBeUndefined();
});

test('focusMainAfterViewChange rescues focus from replaced stage while preserving header focus', () => {
    document.body.innerHTML = `
        <header class="app-header"><button id="hdr-btn">Research</button></header>
        <main id="main-content" tabindex="-1">
            <div class="workbench-stage"><button id="stage-btn">Inner</button></div>
        </main>
    `;
    const main = document.getElementById('main-content');
    const hdrBtn = document.getElementById('hdr-btn');
    const stageBtn = document.getElementById('stage-btn');

    hdrBtn.focus();
    focusMainAfterViewChange();
    expect(hdrBtn).toHaveFocus();

    stageBtn.focus();
    focusMainAfterViewChange();
    expect(main).toHaveFocus();
});
