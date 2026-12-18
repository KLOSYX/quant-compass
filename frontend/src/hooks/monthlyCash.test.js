import { act, renderHook } from '@testing-library/react';
import { useWorkbenchSettings } from './useWorkbenchSettings';
import { buildExecutionPayload } from './workbenchHelpers';

const mount = () => renderHook(() => useWorkbenchSettings([]));
const request = hook => buildExecutionPayload(hook.result.current, true);

beforeEach(() => {
    localStorage.clear();
    jest.useFakeTimers();
    jest.setSystemTime(new Date(2026, 11, 1, 0, 15));
});
afterEach(() => {
    jest.useRealTimers();
    localStorage.clear();
});

test('restore only the authorized amount after reopening this month', () => {
    const first = mount();
    act(() => {
        first.result.current.setAvailableCash('80000');
        first.result.current.setCarryConfirmed(true);
        first.result.current.setAuthorizeNext(true);
    });
    first.unmount();
    jest.setSystemTime(new Date(2026, 11, 31, 23, 55));
    const reopened = mount();
    expect(request(reopened)).toMatchObject({ available_existing_cash: 80000, carry_confirmed: false });
    expect(reopened.result.current.authorizeNext).toBe(false);
    act(() => jest.advanceTimersByTime(5 * 60 * 1000));
    expect(reopened.result.current.availableCash).toBe(0);
    expect(request(reopened).available_existing_cash).toBe(0);
    reopened.unmount();
    expect(request(mount()).available_existing_cash).toBe(0);
});

test.each(['', '0', '-1'])('editing to %p removes the previous amount', value => {
    const first = mount();
    act(() => first.result.current.setAvailableCash('80000'));
    act(() => first.result.current.setAvailableCash(value));
    first.unmount();
    expect(request(mount()).available_existing_cash).toBe(0);
});

test.each(['{', '80000', '{"month":"2026-12","amount":-5}', '{"month":"2026-12","amount":"80000"}'])(
    'ignore invalid saved cash %s', record => {
        localStorage.setItem('availableCash.v1', record);
        expect(request(mount()).available_existing_cash).toBe(0);
    }
);
