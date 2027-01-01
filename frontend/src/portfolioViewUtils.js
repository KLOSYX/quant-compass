export const chartPalette = ['#3D6B59', '#B57D2C', '#4D6B8A', '#8C5E7A', '#C06652', '#7E8C54'];
export const chartText = { fontFamily: 'Plus Jakarta Sans, Noto Sans SC, sans-serif', color: '#454842' };
export const chartTooltip = {
    backgroundColor: 'rgba(28, 30, 27, 0.94)',
    borderColor: 'rgba(255, 255, 255, 0.12)',
    textStyle: { color: '#F7F6F2', fontFamily: 'Plus Jakarta Sans, Noto Sans SC, sans-serif' }
};

export const ASSET_CATEGORY_OPTIONS = ['equity', 'bond', 'commodity', 'gold', 'money_market', 'cash_equivalent', 'other'];
export const getISODate = date => date.toISOString().split('T')[0];

export const formatPercentValue = (value, digits = 2) => (
    value === undefined || value === null || !Number.isFinite(Number(value))
        ? '--' : `${(Number(value) * 100).toFixed(digits)}%`
);
export const formatOptionalPercent = (value, digits = 2) => (
    value === undefined || value === null || !Number.isFinite(Number(value))
        ? '—' : formatPercentValue(value, digits)
);
export const formatRatio = (value, digits = 2) => (
    value === undefined || value === null || !Number.isFinite(Number(value))
        ? '--' : Number(value).toFixed(digits)
);
export const formatDD = (obj, key, fallbackKey) => formatPercentValue(obj?.[key] ?? obj?.[fallbackKey]);
export const formatCny = (value, fallback = '—') => (
    Number.isFinite(value) ? `¥${Number(value).toFixed(2)}` : fallback
);
export const formatLedgerAmount = (value, fallback = '—') => (
    Number.isFinite(value)
        ? value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
        : fallback
);
export const formatMoney = value => {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '--';
    const num = Number(value);
    const abs = Math.abs(num);
    const sign = num < 0 ? '-' : '';
    if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(2)}亿`;
    if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(2)}万`;
    return `${sign}${abs.toFixed(2)}`;
};
export const escapeHtml = value => String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

export const categoryLabel = (category, t) => {
    if (category === 'RiskFree') return t('risk_free_asset');
    const key = `asset_category_${category}`;
    const label = t(key);
    return label === key ? category : label;
};

export function categorySlicesFromPoint(point, fundAssetCategories, t) {
    const source = point?.category_weights && Object.keys(point.category_weights).length > 0
        ? point.category_weights
        : Object.entries(point?.weights || {}).reduce((acc, [code, weight]) => {
            if (Number.isFinite(weight) && weight > 1e-6) {
                const key = code === 'RiskFree' ? 'RiskFree' : (fundAssetCategories?.[code] || 'other');
                acc[key] = (acc[key] || 0) + weight;
            }
            return acc;
        }, {});
    return Object.entries(source)
        .filter(([, weight]) => Number.isFinite(weight) && weight > 1e-6)
        .sort((a, b) => b[1] - a[1])
        .map(([key, weight]) => ({ key, label: categoryLabel(key, t), weight }));
}

const ACTION_META = [
    [['buy', 'buy_overweight', 'substitute_buy'], 'action_buy', 'buy'],
    [['sell', 'reduce'], 'action_sell', 'sell'],
    [['存入', 'deposit'], 'action_deposit', 'deposit'],
    [['取用', 'withdraw'], 'action_withdraw', 'withdraw']
];
export const getAdviceActionMeta = (action, t) => {
    const raw = String(action || '');
    const norm = raw.toLowerCase();
    const hit = ACTION_META.find(([names]) => names.includes(norm) || names.includes(raw));
    return { label: t(hit ? hit[1] : 'action_hold'), badgeClass: hit ? hit[2] : 'hold' };
};

export const getAllocationSignalLabel = (signal, t) => (
    signal === 'undervalued' ? t('allocation_upper')
        : signal === 'overvalued' ? t('allocation_lower') : t('allocation_neutral')
);

export const getStoredNumber = (key, fallback) => {
    const raw = localStorage.getItem(key);
    if (raw === null || raw === undefined || raw === '') return fallback;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : fallback;
};

export const getStoredPercentWithLegacyRatioSupport = (key, fallback) => {
    const parsed = getStoredNumber(key, NaN);
    if (!Number.isFinite(parsed)) return fallback;
    if (parsed > 0 && parsed <= 1) {
        const migrated = parsed * 100;
        localStorage.setItem(key, String(migrated));
        return migrated;
    }
    return parsed;
};

export const sanitizeLegacyHoldings = (holdings = {}) => ({ ...holdings });
export const buildAssetCategoriesPayload = (fundCodes, categories = {}) => Object.fromEntries(
    fundCodes.map(code => [code, ASSET_CATEGORY_OPTIONS.includes(categories[code]) ? categories[code] : 'other'])
);
export const buildSubstituteForPayload = (fundCodes, relationships = {}) => {
    const currentCodes = new Set(fundCodes);
    return Object.fromEntries(
        fundCodes
            .map(code => [code, String(relationships[code] || '').trim()])
            .filter(([code, primary]) => primary && primary !== code && currentCodes.has(primary))
    );
};
export const getRecommendedFrontierPoint = analysis => {
    const index = analysis?.recommended_point_index;
    return Number.isInteger(index) && index >= 0 ? analysis?.efficient_frontier?.[index] || null : null;
};
export const getRecommendationEvidence = analysis => {
    const point = getRecommendedFrontierPoint(analysis);
    const selection = analysis?.recommended_point_selection;
    if (!point || !selection) return null;
    return {
        point,
        eligibleCount: selection.eligible_count ?? 0,
        totalCount: selection.total_count ?? analysis?.efficient_frontier?.length ?? 0,
        confidence: selection.confidence || 'none'
    };
};
