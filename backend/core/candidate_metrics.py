"""Shared candidate primitives: Spinu correlation-ERC, Newey-West CI, risk audit, and metrics."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd
from scipy.stats import t as student_t

from core.classification import aggregate_category_values
from core.constants import COVARIANCE_SHRINKAGE
from core.frontier import estimate_covariance
from core.risk import calculate_drawdown_from_returns

KKT_TOLERANCE = 1e-8
LIQUIDITY = frozenset({"money_market", "cash_equivalent"})
GROWTH_CATEGORIES = ("equity", "gold", "commodity", "other")
GROWTH_CATEGORY_SET = frozenset(GROWTH_CATEGORIES)
LEGACY_LIMITATION_CODES = {
    "hierarchical_correlation": "legacy_vol_blind_flat_buckets",
    "mvo_minimum_variance": "legacy_collapses_to_lowest_vol",
    "erc_full_universe": "legacy_unlevered_cash_collapse",
    "erc_risky_only": "legacy_unlevered_bond_collapse",
}


def monthly_returns(nav: pd.DataFrame) -> pd.DataFrame:
    return (
        pd.DataFrame(nav, copy=False)
        .pct_change(fill_method=None)
        .replace([np.inf, -np.inf], np.nan)
        .dropna()
    )


def sample_correlation(returns: pd.DataFrame) -> pd.DataFrame:
    # A constant growth rate reconstructed from NAV can vary by a few float ULPs.
    constant = returns.max() - returns.min() <= 8 * np.finfo(float).eps
    corr = returns.corr()
    corr.loc[constant, :] = 0.0
    corr.loc[:, constant] = 0.0
    for code in corr:
        corr.loc[code, code] = 1.0
    return corr


def shrunk_covariance(returns: pd.DataFrame) -> pd.DataFrame:
    cov, _ = estimate_covariance(returns)
    constant = returns.max() - returns.min() <= 8 * np.finfo(float).eps
    cov.loc[constant, :] = 0.0
    cov.loc[:, constant] = 0.0
    return cov


def macro_map(categories: Mapping[str, str]) -> dict[str, str]:
    return {
        code: "liquidity" if category in LIQUIDITY or code == "RiskFree" else category
        for code, category in categories.items()
    }


def spinu_gap_bound(n: int, residual: float) -> float:
    """Strong-convexity upper bound f(x) - f(x*) <= n * eps^2 / (2 * COVARIANCE_SHRINKAGE)."""
    return float(n * (residual**2) / (2.0 * COVARIANCE_SHRINKAGE))


def solve_correlation_erc(corr_matrix) -> dict:
    """Solve the positive log-barrier problem and certify stationarity before normalization."""
    if isinstance(corr_matrix, pd.DataFrame):
        if not corr_matrix.columns.is_unique or set(corr_matrix.index) != set(
            corr_matrix.columns
        ):
            raise ValueError("correlation matrix row and column assets must match")
        corr_matrix = corr_matrix.loc[corr_matrix.columns, corr_matrix.columns]
    corr = np.asarray(corr_matrix, dtype=float).copy()
    if corr.ndim != 2 or not len(corr) or corr.shape[0] != corr.shape[1]:
        raise ValueError("a nonempty square correlation matrix is required")
    # pandas represents undefined correlations of constant series as NaN.
    constant = np.isnan(corr.diagonal()) | (corr.diagonal() == 0)
    if not np.allclose(corr.diagonal()[~constant], 1.0, rtol=0, atol=1e-12):
        raise ValueError("invalid correlation diagonal")
    corr[constant, :] = 0
    corr[:, constant] = 0
    np.fill_diagonal(corr, 1)
    if not np.isfinite(corr).all() or not np.allclose(corr, corr.T, rtol=0, atol=1e-12):
        raise ValueError("invalid correlation matrix")
    n = len(corr)
    matrix = (1 - COVARIANCE_SHRINKAGE) * corr + COVARIANCE_SHRINKAGE * np.eye(n)
    if np.max(np.abs(corr)) > 1 + 1e-12 or np.linalg.eigvalsh(matrix).min() <= 0:
        raise ValueError("shrunk correlation matrix must be positive definite")
    budget = 1 / n
    x = np.full(n, np.sqrt(budget))
    for _ in range(100):
        gradient = matrix @ x - budget / x
        if np.max(np.abs(gradient)) < 1e-12:
            break
        direction = np.linalg.solve(matrix + np.diag(budget / x**2), gradient)
        decrement = np.sqrt(max(0.0, float(gradient @ direction)) / budget)
        # The barrier scaled by 1/budget is standard self-concordant.
        x -= direction / (1 + decrement) if decrement > 0.25 else direction
    residual = float(np.max(np.abs(matrix @ x - budget / x)))
    w = x / x.sum()
    verified = bool(
        residual <= KKT_TOLERANCE and np.all(w > 0) and abs(w.sum() - 1) <= 1e-12
    )
    codes = corr_matrix.columns if isinstance(corr_matrix, pd.DataFrame) else range(n)
    return {
        "weights": dict(zip(codes, w.tolist())),
        "optimality_verified": verified,
        "max_kkt_residual": residual,
    }


def newey_west_mean_ci(
    portfolio_returns: np.ndarray | Sequence[float],
) -> tuple[float | None, float | None]:
    """Annualized arithmetic mean 95% CI with Bartlett Newey-West SE and t_{0.975, T-1}."""
    arr = np.asarray(portfolio_returns, dtype=float)
    t_len = len(arr)
    if t_len < 3 or not np.isfinite(arr).all():
        return None, None
    mean = float(np.mean(arr))
    u = arr - mean
    lag = min(t_len - 1, int(np.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0)))))
    omega = float(np.dot(u, u) / t_len)
    for ell in range(1, lag + 1):
        weight = 1.0 - ell / (lag + 1.0)
        gamma = float(np.dot(u[ell:], u[:-ell]) / t_len)
        omega += 2.0 * weight * gamma
    omega_adj = max(0.0, omega) * (t_len / (t_len - 1.0))
    se_ann = 12.0 * float(np.sqrt(omega_adj / t_len))
    t_crit = float(student_t.ppf(0.975, df=t_len - 1))
    ann_mean = 12.0 * mean
    return float(ann_mean - t_crit * se_ann), float(ann_mean + t_crit * se_ann)


def audit_weights(
    weights: Mapping[str, float],
    returns: pd.DataFrame,
    categories: Mapping[str, str],
    names: Mapping[str, str],
    *,
    cov_cache: pd.DataFrame | None = None,
) -> dict:
    assets = []
    groups = {}
    warnings = []
    history = []
    scenarios = []
    volatility = None
    fractions = {}
    if weights:
        vector = pd.Series(weights, dtype=float).reindex(returns.columns, fill_value=0)
        if len(returns) >= 2:
            cov = cov_cache if cov_cache is not None else shrunk_covariance(returns)
            marginal = cov @ vector
            variance = float(vector @ marginal)
            if variance > 0:
                volatility = float(np.sqrt(12 * variance))
                fractions = (vector * marginal / variance).to_dict()
        impacts = (
            returns.mul(vector).T.groupby([categories[c] for c in returns]).sum().T
        )
        totals = impacts.sum(axis=1)
        for month, total in totals.nsmallest(3).items():
            history.append(
                {
                    "month": month.strftime("%Y-%m"),
                    "portfolio_return": float(total),
                    "category_impacts": impacts.loc[month].to_dict(),
                }
            )

    for code, weight in weights.items():
        category = categories[code]
        fraction = fractions.get(code, 0.0) if fractions else None
        high = fraction is not None and fraction > 0.5
        assets.append(
            {
                "code": code,
                "name": names.get(code, code),
                "category": category,
                "capital_weight": weight,
                "variance_contribution": fraction,
                "high_concentration": high,
            }
        )
        group = groups.setdefault(
            category,
            {
                "category": category,
                "capital_weight": 0.0,
                "variance_contribution": 0.0 if fractions else None,
                "high_concentration": False,
            },
        )
        group["capital_weight"] += weight
        if fraction is not None:
            group["variance_contribution"] += fraction
        if high:
            warnings.append(f"asset:{code}")
    for category, group in groups.items():
        if fractions and group["variance_contribution"] > 0.5:
            group["high_concentration"] = True
            warnings.append(f"category:{category}")
    for shocked in [("equity",), ("gold",), ("equity", "gold")]:
        shocks = dict.fromkeys(shocked, -0.15)
        impact = sum(
            shocks.get(cat, 0.0) * g["capital_weight"] for cat, g in groups.items()
        )
        if weights:
            scenarios.append(
                {
                    "id": "_".join(shocked) + "_down_15",
                    "shocks": shocks,
                    "portfolio_return_impact": impact,
                    "loss_per_100k": -100000 * impact,
                }
            )
    if weights:
        growth_weight = float(
            sum(
                w
                for code, w in weights.items()
                if code != "RiskFree" and categories[code] in GROWTH_CATEGORY_SET
            )
        )
        scenarios.append(
            {
                "id": "growth_down_15",
                "shocks": dict.fromkeys(GROWTH_CATEGORIES, -0.15),
                "portfolio_return_impact": float(-0.15 * growth_weight),
                "loss_per_100k": float(15000.0 * growth_weight),
            }
        )
    return {
        "status": "ok" if fractions else "unavailable",
        "portfolio_annualized_volatility": volatility,
        "asset_contributions": assets,
        "category_contributions": list(groups.values()),
        "concentration_warnings": warnings,
        "worst_historical_months": history,
        "deterministic_stress_scenarios": scenarios,
    }


def evaluate_portfolio_metrics(
    weights: Mapping[str, float],
    returns: pd.DataFrame,
    categories: Mapping[str, str],
    names: Mapping[str, str],
    *,
    s: float | None = None,
    optimality_verified: bool = False,
    max_kkt_residual: float | None = None,
    warnings: Sequence[str] = (),
    annual_risk_free_rate: float = 0.0,
    candidate_id: str | None = None,
    method: str | None = None,
    cov_cache: pd.DataFrame | None = None,
) -> dict:
    full = {c: float(weights.get(c, 0.0)) for c in categories} if weights else {}
    audit = audit_weights(full, returns, categories, names, cov_cache=cov_cache)
    growth_share = float(
        sum(
            w
            for code, w in full.items()
            if code != "RiskFree" and categories[code] in GROWTH_CATEGORY_SET
        )
    )
    t_len = int(len(returns))
    window_start = returns.index[0].strftime("%Y-%m") if t_len > 0 else None
    window_end = returns.index[-1].strftime("%Y-%m") if t_len > 0 else None

    cagr = None
    max_drawdown = None
    worst_month = None
    annualized_mean = None
    mean_ci_low = None
    mean_ci_high = None
    if full and t_len > 0:
        vec = pd.Series(full, dtype=float).reindex(returns.columns, fill_value=0.0)
        port_rets = returns @ vec
        arr = port_rets.to_numpy(dtype=float)
        annualized_mean = float(np.mean(arr) * 12.0)
        gross = float(np.prod(1.0 + arr))
        cagr = float(gross ** (12.0 / t_len) - 1.0) if gross > 0.0 else -1.0
        max_drawdown = float(calculate_drawdown_from_returns(port_rets))
        worst_idx = port_rets.idxmin()
        worst_month = {
            "month": worst_idx.strftime("%Y-%m"),
            "portfolio_return": float(port_rets.loc[worst_idx]),
        }
        mean_ci_low, mean_ci_high = newey_west_mean_ci(arr)

    volatility = audit["portfolio_annualized_volatility"]
    sharpe = (
        float((annualized_mean - annual_risk_free_rate) / volatility)
        if annualized_mean is not None and volatility is not None and volatility > 0.0
        else None
    )
    growth_down_15 = (
        {
            "shocks": dict.fromkeys(GROWTH_CATEGORIES, -0.15),
            "portfolio_return_impact": float(-0.15 * growth_share),
            "loss_per_100k": float(15000.0 * growth_share),
        }
        if full
        else None
    )
    payload = {
        "s": None if s is None else float(s),
        "growth_share": growth_share,
        "weights": full,
        "category_weights": aggregate_category_values(full, categories),
        "cagr": cagr,
        "max_drawdown": max_drawdown,
        "worst_month": worst_month,
        "annualized_mean": annualized_mean,
        "mean_ci_low": mean_ci_low,
        "mean_ci_high": mean_ci_high,
        "volatility": volatility,
        "sharpe": sharpe,
        "risk": volatility,
        "return": annualized_mean,
        "window_months": t_len,
        "window_start": window_start,
        "window_end": window_end,
        "growth_down_15": growth_down_15,
        "optimality_verified": bool(optimality_verified),
        "max_kkt_residual": max_kkt_residual,
        "warnings": list(dict.fromkeys(warnings)),
        "risk_audit": audit,
    }
    if candidate_id is not None:
        payload["id"] = candidate_id
        payload["method"] = method or candidate_id
        payload["macro_bucket_map"] = macro_map(categories)
    return payload
