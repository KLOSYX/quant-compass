"""Spinu ERC solvers, Bartlett Newey-West CI, risk audit, and portfolio metric evaluation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import combinations

import numpy as np
import pandas as pd
from scipy.stats import t as student_t

from core.domain import (
    COVARIANCE_SHRINKAGE,
    aggregate_category_values,
    normalize_asset_categories,
)
from core.execution_optimizer import strategic_fund_codes
from core.frontier import estimate_covariance
from core.risk import calculate_drawdown_from_returns

KKT_TOLERANCE = 1e-8
LIQUIDITY = frozenset({"money_market", "cash_equivalent"})
GROWTH_CATEGORIES = ("equity", "gold", "commodity", "other")
GROWTH_CATEGORY_SET = frozenset(GROWTH_CATEGORIES)


def monthly_returns(nav: pd.DataFrame) -> pd.DataFrame:
    return (
        pd.DataFrame(nav, copy=False)
        .pct_change(fill_method=None)
        .replace([np.inf, -np.inf], np.nan)
        .dropna()
    )


def _zero_const(
    mat: pd.DataFrame, returns: pd.DataFrame, *, diag_one: bool = False
) -> pd.DataFrame:
    const = returns.max() - returns.min() <= 8 * np.finfo(float).eps
    mat.loc[const, :] = 0.0
    mat.loc[:, const] = 0.0
    if diag_one:
        for code in mat:
            mat.loc[code, code] = 1.0
    return mat


def sample_correlation(returns: pd.DataFrame) -> pd.DataFrame:
    return _zero_const(returns.corr(), returns, diag_one=True)


def shrunk_covariance(returns: pd.DataFrame) -> pd.DataFrame:
    return _zero_const(estimate_covariance(returns)[0], returns)


def macro_map(categories: Mapping[str, str]) -> dict[str, str]:
    return {
        c: "liquidity" if cat in LIQUIDITY or c == "RiskFree" else cat
        for c, cat in categories.items()
    }


def spinu_gap_bound(n: int, residual: float) -> float:
    return float(n * (residual**2) / (2.0 * COVARIANCE_SHRINKAGE))


def solve_correlation_erc(corr_matrix) -> dict:
    if isinstance(corr_matrix, pd.DataFrame):
        if not corr_matrix.columns.is_unique or set(corr_matrix.index) != set(
            corr_matrix.columns
        ):
            raise ValueError("correlation matrix row and column assets must match")
        corr_matrix = corr_matrix.loc[corr_matrix.columns, corr_matrix.columns]
    corr = np.asarray(corr_matrix, dtype=float).copy()
    if corr.ndim != 2 or not len(corr) or corr.shape[0] != corr.shape[1]:
        raise ValueError("a nonempty square correlation matrix is required")
    const = np.isnan(corr.diagonal()) | (corr.diagonal() == 0)
    if not np.allclose(corr.diagonal()[~const], 1.0, rtol=0, atol=1e-12):
        raise ValueError("invalid correlation diagonal")
    corr[const, :] = corr[:, const] = 0
    np.fill_diagonal(corr, 1)
    if not np.isfinite(corr).all() or not np.allclose(corr, corr.T, rtol=0, atol=1e-12):
        raise ValueError("invalid correlation matrix")
    n = len(corr)
    mat = (1 - COVARIANCE_SHRINKAGE) * corr + COVARIANCE_SHRINKAGE * np.eye(n)
    if np.max(np.abs(corr)) > 1 + 1e-12 or np.linalg.eigvalsh(mat).min() <= 0:
        raise ValueError("shrunk correlation matrix must be positive definite")
    budget, x = 1 / n, np.full(n, np.sqrt(1 / n))
    for _ in range(100):
        grad = mat @ x - budget / x
        if np.max(np.abs(grad)) < 1e-12:
            break
        step = np.linalg.solve(mat + np.diag(budget / x**2), grad)
        dec = np.sqrt(max(0.0, float(grad @ step)) / budget)
        x -= step / (1 + dec) if dec > 0.25 else step
    residual = float(np.max(np.abs(mat @ x - budget / x)))
    w = x / x.sum()
    codes = corr_matrix.columns if isinstance(corr_matrix, pd.DataFrame) else range(n)
    return {
        "weights": dict(zip(codes, w.tolist())),
        "optimality_verified": bool(
            residual <= KKT_TOLERANCE and np.all(w > 0) and abs(w.sum() - 1) <= 1e-12
        ),
        "max_kkt_residual": residual,
    }


def _solve_cov_erc(
    sample: pd.DataFrame,
) -> tuple[dict[str, float] | None, float, float, bool]:
    codes = list(sample.columns)
    cov = shrunk_covariance(sample)
    sigma = np.sqrt(np.maximum(np.diag(cov.to_numpy(dtype=float)), 0.0))
    if np.any(sigma <= 0.0):
        return None, float("inf"), float("inf"), False
    corr_res = solve_correlation_erc(sample_correlation(sample))
    x_c = np.array([corr_res["weights"][c] for c in codes], dtype=float) / sigma
    w_vec = x_c / x_c.sum()
    rc = w_vec * (cov.loc[codes, codes].to_numpy(dtype=float) @ w_vec)
    rc_sum = float(rc.sum())
    c_res = float(corr_res["max_kkt_residual"])
    max_res = max(
        c_res,
        float(np.max(np.abs(rc / rc_sum - 1.0 / len(codes))))
        if rc_sum > 0.0
        else float("inf"),
    )
    ok = bool(
        corr_res["optimality_verified"]
        and max_res <= KKT_TOLERANCE
        and np.all(w_vec > 0.0)
        and abs(float(w_vec.sum()) - 1.0) <= 1e-12
    )
    return dict(zip(codes, w_vec.tolist())), max_res, c_res, ok


def bartlett_hac_variance(values: np.ndarray, *, lag: int | None = None) -> float:
    n = len(values)
    u = values - float(np.mean(values))
    max_lag = min(
        n - 1, int(np.floor(4.0 * ((n / 100.0) ** (2.0 / 9.0)))) if lag is None else lag
    )
    omega = float(np.dot(u, u) / n) + sum(
        2.0 * (1.0 - ell / (max_lag + 1.0)) * float(np.dot(u[ell:], u[:-ell]) / n)
        for ell in range(1, max_lag + 1)
    )
    return max(0.0, omega)


def newey_west_mean_ci(
    portfolio_returns: np.ndarray | Sequence[float],
) -> tuple[float | None, float | None]:
    arr = np.asarray(portfolio_returns, dtype=float)
    n = len(arr)
    if n < 3 or not np.isfinite(arr).all():
        return None, None
    se = 12.0 * float(np.sqrt(bartlett_hac_variance(arr) * (n / (n - 1.0)) / n))
    half = float(student_t.ppf(0.975, df=n - 1)) * se
    mean = 12.0 * float(np.mean(arr))
    return float(mean - half), float(mean + half)


def audit_weights(
    weights: Mapping[str, float],
    returns: pd.DataFrame,
    categories: Mapping[str, str],
    names: Mapping[str, str],
    *,
    cov_cache: pd.DataFrame | None = None,
) -> dict:
    assets, groups, warnings, history, scenarios = [], {}, [], [], []
    volatility, fractions = None, {}
    if weights:
        vec = pd.Series(weights, dtype=float).reindex(returns.columns, fill_value=0)
        if len(returns) >= 2:
            cov = cov_cache if cov_cache is not None else shrunk_covariance(returns)
            marginal = cov @ vec
            if (var := float(vec @ marginal)) > 0:
                volatility, fractions = (
                    float(np.sqrt(12 * var)),
                    (vec * marginal / var).to_dict(),
                )
        impacts = returns.mul(vec).T.groupby([categories[c] for c in returns]).sum().T
        history = [
            {
                "month": m.strftime("%Y-%m"),
                "portfolio_return": float(tot),
                "category_impacts": impacts.loc[m].to_dict(),
            }
            for m, tot in impacts.sum(axis=1).nsmallest(3).items()
        ]

    for code, weight in weights.items():
        cat = categories[code]
        frac = fractions.get(code, 0.0) if fractions else None
        high = frac is not None and frac > 0.5
        assets.append(
            {
                "code": code,
                "name": names.get(code, code),
                "category": cat,
                "capital_weight": weight,
                "variance_contribution": frac,
                "high_concentration": high,
            }
        )
        grp = groups.setdefault(
            cat,
            {
                "category": cat,
                "capital_weight": 0.0,
                "variance_contribution": 0.0 if fractions else None,
                "high_concentration": False,
            },
        )
        grp["capital_weight"] += weight
        if frac is not None:
            grp["variance_contribution"] += frac
        if high:
            warnings.append(f"asset:{code}")

    for cat, grp in groups.items():
        if fractions and grp["variance_contribution"] > 0.5:
            grp["high_concentration"] = True
            warnings.append(f"category:{cat}")

    if weights:
        shocks = [
            (
                "_".join(s) + "_down_15",
                s,
                sum(groups[c]["capital_weight"] for c in s if c in groups),
            )
            for s in (("equity",), ("gold",), ("equity", "gold"))
        ]
        shocks.append(
            (
                "growth_down_15",
                GROWTH_CATEGORIES,
                float(
                    sum(
                        w
                        for c, w in weights.items()
                        if c != "RiskFree" and categories[c] in GROWTH_CATEGORY_SET
                    )
                ),
            )
        )
        for sid, shocked, weight_sum in shocks:
            impact = float(-0.15 * weight_sum)
            scenarios.append(
                {
                    "id": sid,
                    "shocks": dict.fromkeys(shocked, -0.15),
                    "portfolio_return_impact": impact,
                    "loss_per_100k": float(-100000 * impact),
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
    t_len = int(len(returns))
    cagr = max_dd = worst_month = ann_mean = ci_lo = ci_hi = None
    if full and t_len > 0:
        port = returns @ pd.Series(full, dtype=float).reindex(
            returns.columns, fill_value=0.0
        )
        arr = port.to_numpy(dtype=float)
        ann_mean = float(np.mean(arr) * 12.0)
        gross = float(np.prod(1.0 + arr))
        cagr = float(gross ** (12.0 / t_len) - 1.0) if gross > 0.0 else -1.0
        max_dd = float(calculate_drawdown_from_returns(port))
        w_idx = port.idxmin()
        worst_month = {
            "month": w_idx.strftime("%Y-%m"),
            "portfolio_return": float(port.loc[w_idx]),
        }
        ci_lo, ci_hi = newey_west_mean_ci(arr)
    vol = audit["portfolio_annualized_volatility"]
    g_down = next(
        (
            {k: sc[k] for k in ("shocks", "portfolio_return_impact", "loss_per_100k")}
            for sc in audit["deterministic_stress_scenarios"]
            if sc["id"] == "growth_down_15"
        ),
        None,
    )
    payload = {
        "s": None if s is None else float(s),
        "growth_share": float(
            sum(
                w
                for c, w in full.items()
                if c != "RiskFree" and categories[c] in GROWTH_CATEGORY_SET
            )
        ),
        "weights": full,
        "category_weights": aggregate_category_values(full, categories),
        "cagr": cagr,
        "max_drawdown": max_dd,
        "worst_month": worst_month,
        "annualized_mean": ann_mean,
        "mean_ci_low": ci_lo,
        "mean_ci_high": ci_hi,
        "volatility": vol,
        "sharpe": float((ann_mean - annual_risk_free_rate) / vol)
        if ann_mean is not None and vol and vol > 0.0
        else None,
        "risk": vol,
        "return": ann_mean,
        "window_months": t_len,
        "window_start": returns.index[0].strftime("%Y-%m") if t_len else None,
        "window_end": returns.index[-1].strftime("%Y-%m") if t_len else None,
        "growth_down_15": g_down,
        "optimality_verified": bool(optimality_verified),
        "max_kkt_residual": max_kkt_residual,
        "warnings": list(dict.fromkeys(warnings)),
        "risk_audit": audit,
    }
    if candidate_id is not None:
        payload.update(
            id=candidate_id,
            method=method or candidate_id,
            macro_bucket_map=macro_map(categories),
        )
    return payload


def detect_duplicate_exposures(returns, substitute_for, fund_names, threshold=0.98):
    codes = strategic_fund_codes(returns.columns, substitute_for)
    obs = returns[codes].dropna()
    if len(obs) < 2:
        return []
    corr = sample_correlation(obs)
    return [
        {
            "code_a": a,
            "code_b": b,
            "name_a": fund_names.get(a, a),
            "name_b": fund_names.get(b, b),
            "correlation": float(corr.at[a, b]),
            "suggested_action": "link_as_substitute",
        }
        for a, b in combinations(codes, 2)
        if corr.at[a, b] >= threshold
    ]


def calculate_candidate_risk_audit(weights, nav_df, asset_categories, fund_names):
    if set(weights) - set(nav_df):
        raise ValueError(
            "candidate weights contain assets outside the analysis universe"
        )
    vec = np.array(list(weights.values()), dtype=float)
    if not np.isfinite(vec).all() or np.any(vec < 0) or abs(vec.sum() - 1) > 1e-8:
        raise ValueError("candidate weights must be nonnegative and sum to one")
    return audit_weights(
        weights,
        monthly_returns(nav_df[[c for c in nav_df if weights.get(c, 0) > 0]]),
        normalize_asset_categories(nav_df.columns, asset_categories),
        fund_names,
    )
