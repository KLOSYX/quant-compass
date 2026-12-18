import * as metrics from 'web-vitals';
import reportWebVitals from './reportWebVitals';

vi.mock('web-vitals', () => ({
    onCLS: vi.fn(), onINP: vi.fn(), onFCP: vi.fn(), onLCP: vi.fn(), onTTFB: vi.fn()
}));

test('web vitals remain opt-in and register each supported metric', async () => {
    expect(reportWebVitals()).toBeUndefined();
    const callback = vi.fn();
    await reportWebVitals(callback);
    for (const metric of Object.values(metrics)) {
        expect(metric).toHaveBeenCalledTimes(1);
        expect(metric).toHaveBeenCalledWith(callback);
    }
});
