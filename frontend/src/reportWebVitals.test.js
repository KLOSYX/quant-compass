import reportWebVitals from './reportWebVitals';

jest.mock('web-vitals', () => ({
    onCLS: jest.fn(), onINP: jest.fn(), onFCP: jest.fn(), onLCP: jest.fn(), onTTFB: jest.fn()
}));

test('web vitals remain opt-in and register each supported metric', async () => {
    expect(reportWebVitals()).toBeUndefined();
    const callback = jest.fn();
    await reportWebVitals(callback);
    for (const metric of Object.values(require('web-vitals'))) {
        expect(metric).toHaveBeenCalledTimes(1);
        expect(metric).toHaveBeenCalledWith(callback);
    }
});
