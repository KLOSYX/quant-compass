"""Risk metrics, weight validation, asset diagnostics, and reference basket construction."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, ROUND_CEILING

import numpy as np
import pandas as pd

from core.domain import InvalidInputError, finite_number, non_negative_number


# --- Weight & holding validation ---
def validate_initial_holdings(
    initial_holdings: Mapping[str, object] | None,
    valid_columns: Sequence[str],
    *,
    field_name: str = "initial_holdings",
    universe_name: str = "current analysis universe",
) -> dict[str, float]:
    if initial_holdings is None:
        return {}
    if not isinstance(initial_holdings, Mapping):
        raise ValueError(f"{field_name} must be a mapping of asset code to amount")
    valid_set = set(valid_columns)
    parsed: dict[str, float] = {}
    unknown: list[str] = []
    for raw_code, raw_val in initial_holdings.items():
        code = str(raw_code)
        amount = non_negative_number(raw_val, f"{field_name}.{code}")
        parsed[code] = amount
        if amount > 1e-12 and code not in valid_set:
            unknown.append(code)
    if unknown:
        raise ValueError(
            f"{field_name} contain assets outside the {universe_name}: "
            + ", ".join(sorted(unknown))
        )
    return parsed


def normalize_weights(
    weights_dict: Mapping[str, float],
    columns: Sequence[str],
    *,
    include_risk_free: bool = True,
) -> pd.Series:
    parsed = {str(c): finite_number(w, f"weight {c}") for c, w in weights_dict.items()}
    weights = (
        pd.Series(parsed, dtype=float).reindex(columns).fillna(0.0).clip(lower=0.0)
    )
    if not include_risk_free and "RiskFree" in weights.index:
        weights["RiskFree"] = 0.0
    total = float(weights.sum())
    return weights / total if total > 0 else weights


def normalize_risky_weights(
    weights_dict: Mapping[str, float], columns: Sequence[str]
) -> pd.Series:
    return normalize_weights(
        weights_dict, [c for c in columns if c != "RiskFree"], include_risk_free=False
    )


def validate_weight_universe(
    weights_dict: Mapping[str, float], columns: Sequence[str]
) -> None:
    parsed = {c: finite_number(v, f"weight {c}") for c, v in weights_dict.items()}
    unknown = sorted(set(parsed) - set(columns))
    if unknown:
        raise InvalidInputError(
            "weights contain assets outside the current analysis universe: "
            + ", ".join(unknown)
        )
    if any(v < 0 for v in parsed.values()):
        raise InvalidInputError("weights must be non-negative")
    total = sum(parsed.values())
    if total <= 1e-12:
        raise InvalidInputError(
            "weights must allocate positive weight to at least one available asset"
        )
    if abs(total - 1.0) > 1e-6:
        raise InvalidInputError(f"weights must sum to 1 (received {total:.8f})")


def decompose_selected_weights(
    weights_dict: Mapping[str, float], columns: Sequence[str]
) -> dict[str, pd.Series | float]:
    validate_weight_universe(weights_dict, columns)
    full = normalize_weights(weights_dict, columns)
    rf_ratio = float(full.get("RiskFree", 0.0))
    non_rf_ratio = float(full.drop("RiskFree", errors="ignore").sum())
    return {
        "full_weights": full,
        "risky_weights": normalize_risky_weights(full.to_dict(), columns),
        "base_non_riskfree_fund_ratio": non_rf_ratio,
        "base_risky_ratio": non_rf_ratio,
        "base_risk_free_ratio": rf_ratio,
    }


def get_frontier_weight_bounds(
    columns: Sequence[str],
) -> tuple[tuple[float, float], ...]:
    return tuple((0.0, 1.0) for _ in columns)


def get_frontier_initial_guess(columns: Sequence[str]) -> np.ndarray:
    cols = list(columns)
    if "RiskFree" in cols:
        guess = np.zeros(len(cols), dtype=float)
        guess[cols.index("RiskFree")] = 1.0
        return guess
    return np.full(len(cols), 1.0 / len(cols), dtype=float)


def append_fee_warnings(
    warnings: list[str],
    fund_fees: Mapping[str, float],
    *,
    apply_fund_fees_to_history: bool,
) -> None:
    if not any(abs(fee) > 1e-12 for fee in fund_fees.values()):
        return
    warnings.append(
        "已按输入管理费对历史净值额外扣减。若使用的是公募基金单位净值，这通常会重复计入管理费。"
        if apply_fund_fees_to_history
        else "历史回测默认不额外扣减管理费，因为基金单位净值通常已包含管理费影响。"
    )


# --- Drawdown, CVaR, and shared return-series metrics ---
def cvar_tail_mass(observations: int, confidence: float) -> Decimal:
    if observations <= 0:
        return Decimal("0")
    return Decimal(int(observations)) * (Decimal("1") - Decimal(str(float(confidence))))


def cvar_tail_observation_count(observations: int, confidence: float) -> int:
    if observations <= 0:
        return 0
    mass = cvar_tail_mass(observations, confidence)
    return (
        1 if mass <= 0 else max(1, int(mass.to_integral_value(rounding=ROUND_CEILING)))
    )


def calculate_max_drawdown(nav_series: pd.Series) -> float:
    """Return max drawdown as a non-positive decimal (e.g., -0.2 for -20%)."""
    if nav_series.empty:
        return 0.0
    nav = pd.Series(nav_series, dtype=float)
    drawdowns = nav / nav.cummax().replace(0, np.nan) - 1
    finite = drawdowns.replace([np.inf, -np.inf], np.nan).dropna()
    return 0.0 if finite.empty else float(finite.min())


def calculate_nav_max_drawdown(nav_series: pd.Series) -> float:
    return abs(calculate_max_drawdown(nav_series))


def calculate_drawdown_from_returns(returns: pd.Series) -> float:
    if returns.empty:
        return 0.0
    nav = pd.concat(
        [
            pd.Series([1.0], dtype=float),
            (1 + returns.astype(float)).cumprod().reset_index(drop=True),
        ],
        ignore_index=True,
    )
    return abs(calculate_max_drawdown(nav))


def calculate_cvar_loss(returns: pd.Series, confidence: float) -> float:
    """Exact empirical tail expected loss (Acerbi-Tasche / Rockafellar-Uryasev)."""
    if returns.empty:
        return 0.0
    clean = pd.Series(returns, dtype=float).replace([np.inf, -np.inf], np.nan).dropna()
    if clean.empty:
        return 0.0
    losses = np.sort((-clean).to_numpy(dtype=float))[::-1]
    tail_mass_dec = cvar_tail_mass(len(losses), confidence)
    tail_mass = float(tail_mass_dec)
    if tail_mass <= 1e-12:
        return max(0.0, float(losses[0]))
    full_count = int(tail_mass_dec // 1)
    if full_count >= len(losses):
        return max(0.0, float(losses.mean()))
    remainder = float(tail_mass_dec - Decimal(full_count))
    tail_sum = float(losses[:full_count].sum()) + (
        remainder * float(losses[full_count]) if remainder > 1e-12 else 0.0
    )
    return max(0.0, float(tail_sum / tail_mass))


def calculate_cvar_diagnostics(
    returns: pd.Series,
    confidence: float,
    *,
    risk_horizon_days: int,
    minimum_tail_observations: int,
    observation_stride: int = 1,
) -> dict:
    clean = returns.astype(float).replace([np.inf, -np.inf], np.nan).dropna()
    eff_obs = (
        int(np.ceil(len(clean) / max(1, observation_stride))) if not clean.empty else 0
    )
    tail_count = cvar_tail_observation_count(eff_obs, confidence)
    return {
        "return_observations": int(len(clean)),
        "effective_return_observations": eff_obs,
        "cvar_effective_tail_count": tail_count,
        "risk_horizon_days": int(risk_horizon_days),
        "cvar_confidence": float(confidence),
        "cvar_loss": float(calculate_cvar_loss(clean, confidence)),
        "minimum_tail_observations": int(minimum_tail_observations),
        "confidence_status": "adequate"
        if tail_count >= minimum_tail_observations
        else "low",
    }


def calculate_rolling_horizon_returns(
    daily_nav: pd.Series, risk_horizon_days: int
) -> pd.Series:
    if risk_horizon_days < 1:
        raise ValueError("risk_horizon_days must be at least 1")
    clean = (
        daily_nav.astype(float).replace([np.inf, -np.inf], np.nan).dropna().sort_index()
    )
    return clean.pct_change(periods=risk_horizon_days).dropna()


def summarize_monthly_returns(
    returns: Sequence[float] | pd.Series,
    *,
    cvar_confidence: float = 0.95,
    excess_returns: Sequence[float] | None = None,
) -> dict[str, float | int]:
    """Shared monthly return-series summary for frontier ablation and walk-forward."""
    series = pd.Series(returns, dtype=float)
    n = len(series)
    ann_return = (
        float((1 + series).prod() ** (12 / n) - 1) if (1 + series).min() > 0 else -1.0
    )
    vol = float(series.std(ddof=0) * np.sqrt(12))
    ann_excess = (
        float(pd.Series(excess_returns, dtype=float).mean() * 12)
        if excess_returns is not None
        else ann_return
    )
    return {
        "observations": int(n),
        "annualized_return": ann_return,
        "annualized_excess_return": ann_excess,
        "annualized_volatility": vol,
        "sharpe": float(ann_excess / vol) if vol > 1e-9 else 0.0,
        "max_drawdown": float(calculate_drawdown_from_returns(series)),
        "cvar_loss": float(calculate_cvar_loss(series, cvar_confidence)),
    }


def estimate_account_risk(
    total_return_nav,
    holdings,
    total_wealth,
    *,
    confidence=0.95,
    horizon=21,
    data_verified=True,
):
    """Historical scenario proxy at projected exposures (Cash/receivables earn 0)."""
    missing = {
        "basis": "projected_account_frozen_exposures",
        "status": "unavailable",
        "cvar_loss": None,
        "max_drawdown": None,
        "annualized_volatility": None,
        "horizon_days": horizon,
    }
    active = {c: v for c, v in holdings.items() if v > 1e-9}
    if not data_verified or total_return_nav is None or total_wealth <= 0 or not active:
        return missing
    if set(active) - set(total_return_nav.columns):
        return {**missing, "reason": "missing_held_asset_returns"}
    returns = (
        total_return_nav[list(active)]
        .dropna(how="all")
        .ffill()
        .dropna()
        .pct_change(fill_method=None)
        .dropna()
    )
    if len(returns) < horizon + 1:
        return {**missing, "reason": "insufficient_observations"}
    acct_ret = returns.mul(pd.Series(active) / total_wealth).sum(axis=1)
    scenarios = ((1 + acct_ret).rolling(horizon).apply(np.prod, raw=True) - 1).dropna()
    diag = calculate_cvar_diagnostics(
        scenarios,
        confidence,
        risk_horizon_days=horizon,
        minimum_tail_observations=5,
        observation_stride=horizon,
    )
    return {
        "basis": "projected_account_frozen_exposures",
        "status": diag["confidence_status"],
        "cvar_loss": calculate_cvar_loss(scenarios, confidence),
        "max_drawdown": calculate_drawdown_from_returns(acct_ret),
        "annualized_volatility": float(acct_ret.std(ddof=1) * np.sqrt(252)),
        "observations": len(returns),
        "horizon_days": horizon,
        "effective_tail_count": diag["cvar_effective_tail_count"],
        "cash_and_receivables_return": 0.0,
    }


def calculate_asset_diagnostics(
    df_nav: pd.DataFrame,
    fund_names: Mapping[str, str],
    efficient_frontier: Sequence[dict],
) -> list[dict]:
    if df_nav.empty:
        return []
    rets = df_nav.pct_change(fill_method=None).dropna()
    means = rets.mean()
    vols = rets.std(ddof=1) * np.sqrt(12)
    if "RiskFree" in vols:
        vols["RiskFree"] = 0.0
    years = max((df_nav.index[-1] - df_nav.index[0]).days / 365.25, 0.0)

    def _safe(val: float) -> float:
        return float(val) if np.isfinite(val) else 0.0

    rf_return = _safe(float(means.get("RiskFree", 0.0) * 12))
    risky_sharpes = {}
    for code in df_nav.columns:
        if code == "RiskFree":
            continue
        vol = _safe(float(vols.get(code, 0.0)))
        excess = _safe(float(means.get(code, 0.0) * 12)) - rf_return
        risky_sharpes[code] = (
            (float("inf") if excess > 0 else 0.0) if vol <= 1e-12 else excess / vol
        )

    ranks = {
        c: r
        for r, (c, _) in enumerate(
            sorted(risky_sharpes.items(), key=lambda x: x[1], reverse=True), 1
        )
    }
    diagnostics = []
    for code in df_nav.columns:
        nav = df_nav[code]
        ann_ret = _safe(float(means.get(code, 0.0) * 12))
        vol = _safe(float(vols.get(code, 0.0)))
        weights = np.array(
            [float(p["weights"].get(code, 0.0)) for p in efficient_frontier],
            dtype=float,
        )
        points_used = int(np.sum(weights > 1e-6))
        sharpe = None if code == "RiskFree" else float(risky_sharpes.get(code, 0.0))
        if sharpe is not None and not np.isfinite(sharpe):
            sharpe = None
        status = (
            "risk_free_anchor"
            if code == "RiskFree"
            else (
                "selected_on_frontier"
                if points_used > 0
                else (
                    "below_risk_free"
                    if ann_ret <= rf_return + 1e-9
                    else "unused_in_sample"
                )
            )
        )
        diagnostics.append(
            {
                "code": code,
                "name": fund_names.get(code, code),
                "sample_total_return": float(nav.iloc[-1] / nav.iloc[0] - 1),
                "sample_cagr": (
                    float((nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1)
                    if years > 0 and nav.iloc[0] > 0 and nav.iloc[-1] > 0
                    else 0.0
                ),
                "sample_annualized_return": ann_ret,
                "optimizer_expected_return": ann_ret,
                "annualized_volatility": vol,
                "max_drawdown": calculate_nav_max_drawdown(nav),
                "sharpe_vs_riskfree": sharpe,
                "sharpe_rank": None if code == "RiskFree" else ranks.get(code),
                "frontier_points_used": points_used,
                "frontier_point_count": len(efficient_frontier),
                "max_frontier_weight": float(weights.max()) if weights.size else 0.0,
                "avg_frontier_weight": float(weights.mean()) if weights.size else 0.0,
                "status": status,
            }
        )
    return diagnostics


# --- Scale-invariant reference basket ---
def build_reference_basket(
    total_return_series: pd.DataFrame,
    weight_schedule: Mapping[str, float] | pd.DataFrame,
    rebalance_effective_dates: Sequence | None = None,
    valuation_calendar: Sequence | None = None,
    missing_data_policy: str = "raise",
) -> pd.Series:
    """Monthly-rebalanced basket whose weights apply only after their effective date."""
    if missing_data_policy not in {"raise", "ffill"}:
        raise ValueError("missing_data_policy must be 'raise' or 'ffill'")
    levels = total_return_series.astype(float).copy()
    levels.index = pd.to_datetime(levels.index)
    levels = levels.sort_index()
    if valuation_calendar is not None:
        levels = levels.reindex(
            pd.DatetimeIndex(pd.to_datetime(list(valuation_calendar))).sort_values()
        )
    levels = levels.replace([np.inf, -np.inf], np.nan)
    if missing_data_policy == "ffill":
        levels = levels.ffill()
    if levels.empty or levels.isna().any().any():
        raise ValueError("total return series contains unavailable observations")
    if (levels <= 0).any().any():
        raise ValueError("total return series must be strictly positive")

    columns = list(levels.columns)
    if isinstance(weight_schedule, pd.DataFrame):
        sched = weight_schedule.copy()
        sched.index = pd.to_datetime(sched.index)
        sched = sched.sort_index()
    else:
        sched = pd.DataFrame([dict(weight_schedule)], index=[levels.index[0]])
    if sched.empty:
        raise ValueError("weight_schedule must not be empty")
    unknown = sorted(set(sched.columns) - set(columns))
    if unknown and (sched[unknown].fillna(0.0).abs() > 1e-12).any().any():
        raise ValueError(
            "weight schedule contains assets outside the reference universe: "
            + ", ".join(unknown)
        )
    sched = pd.DataFrame(
        [normalize_weights(r.to_dict(), columns) for _, r in sched.iterrows()],
        index=sched.index,
        columns=columns,
    )
    if sched.index[0] > levels.index[0]:
        raise ValueError(
            "weight_schedule must be effective by the first valuation date"
        )

    if rebalance_effective_dates is None:
        idx = levels.index
        rebalances = {
            idx[i]
            for i in range(len(idx))
            if i == 0
            or (idx[i].year, idx[i].month) != (idx[i - 1].year, idx[i - 1].month)
        }
    else:
        rebalances = set(
            pd.DatetimeIndex(pd.to_datetime(list(rebalance_effective_dates)))
        )

    shares = sched.loc[: levels.index[0]].iloc[-1] / levels.iloc[0]
    values = {levels.index[0]: 1.0}
    for pos in range(1, len(levels)):
        ts, prices = levels.index[pos], levels.iloc[pos]
        wealth = float((shares * prices).sum())
        if not np.isfinite(wealth) or wealth <= 0:
            raise ValueError(
                "reference basket wealth became non-finite or non-positive"
            )
        values[ts] = wealth
        if ts in rebalances:
            eff = sched.loc[:ts]
            if eff.empty:
                raise ValueError(f"no reference weights are available at {ts}")
            shares = wealth * eff.iloc[-1] / prices
    result = pd.Series(values, dtype=float, name="reference_basket")
    return result / float(result.iloc[0])


def apply_fund_fee_drag(
    df_nav: pd.DataFrame, fund_fees: dict[str, float]
) -> pd.DataFrame:
    rets = df_nav.pct_change(fill_method=None).dropna(how="all")
    for c in rets.columns:
        if c != "RiskFree":
            rets[c] -= fund_fees.get(c, 0.0) / 12
    dragged = (1 + rets).cumprod()
    if df_nav.empty:
        return dragged
    anchor = pd.DataFrame(
        [np.ones(len(df_nav.columns))], index=[df_nav.index[0]], columns=df_nav.columns
    )
    return pd.concat([anchor, dragged])


def prepare_nav_for_analysis(
    df_nav: pd.DataFrame,
    fund_fees: dict[str, float],
    *,
    apply_fund_fees_to_history: bool,
) -> pd.DataFrame:
    return (
        apply_fund_fee_drag(df_nav, fund_fees)
        if apply_fund_fees_to_history
        else df_nav.copy()
    )


def ensure_risk_free_column(
    df_nav: pd.DataFrame,
    fund_names: dict[str, str],
    *,
    weights_dict: dict[str, float] | None = None,
    holdings_dict: dict[str, float] | None = None,
) -> tuple[pd.DataFrame, dict[str, str]]:
    if "RiskFree" in df_nav.columns or not any(
        float(src.get("RiskFree", 0.0)) > 1e-12
        for src in (weights_dict or {}, holdings_dict or {})
    ):
        return df_nav, fund_names
    out = df_nav.copy()
    out["RiskFree"] = 1.0
    return out, {**fund_names, "RiskFree": fund_names.get("RiskFree", "无风险资产")}
