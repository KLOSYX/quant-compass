"""Strategic target comparisons on completed monthly total-return observations."""

from itertools import combinations

import numpy as np
import pandas as pd

from core.classification import aggregate_category_values, normalize_asset_categories
from core.constants import COVARIANCE_SHRINKAGE
from core.execution_optimizer import strategic_fund_codes
from core.frontier import estimate_covariance


KKT_TOLERANCE = 1e-8
LIQUIDITY = {"money_market", "cash_equivalent"}


def _monthly_returns(nav):
    # Provider metadata includes other DataFrames and is irrelevant to arithmetic.
    return (
        pd.DataFrame(nav, copy=False)
        .pct_change(fill_method=None)
        .replace([np.inf, -np.inf], np.nan)
        .dropna()
    )


def _correlation(returns):
    # A constant growth rate reconstructed from NAV can vary by a few float ULPs.
    constant = returns.max() - returns.min() <= 8 * np.finfo(float).eps
    corr = returns.corr()
    corr.loc[constant, :] = 0.0
    corr.loc[:, constant] = 0.0
    for code in corr:
        corr.loc[code, code] = 1.0
    return corr


def detect_duplicate_exposures(returns, substitute_for, fund_names, threshold=0.98):
    codes = strategic_fund_codes(returns.columns, substitute_for)
    observations = returns[codes].dropna()
    if len(observations) < 2:
        return []
    corr = _correlation(observations)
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


def solve_correlation_erc(corr_matrix):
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


def _macro_map(categories):
    return {
        code: "liquidity" if category in LIQUIDITY or code == "RiskFree" else category
        for code, category in categories.items()
    }


def _covariance(returns):
    cov, _ = estimate_covariance(returns)
    constant = returns.max() - returns.min() <= 8 * np.finfo(float).eps
    cov.loc[constant, :] = 0
    cov.loc[:, constant] = 0
    return cov


def _audit(weights, returns, categories, names):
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
            marginal = _covariance(returns) @ vector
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
    return {
        "status": "ok" if fractions else "unavailable",
        "portfolio_annualized_volatility": volatility,
        "asset_contributions": assets,
        "category_contributions": list(groups.values()),
        "concentration_warnings": warnings,
        "worst_historical_months": history,
        "deterministic_stress_scenarios": scenarios,
    }


def calculate_candidate_risk_audit(weights, nav_df, asset_categories, fund_names):
    if set(weights) - set(nav_df):
        raise ValueError(
            "candidate weights contain assets outside the analysis universe"
        )
    vector = np.array(list(weights.values()), dtype=float)
    if (
        not np.isfinite(vector).all()
        or np.any(vector < 0)
        or abs(vector.sum() - 1) > 1e-8
    ):
        raise ValueError("candidate weights must be nonnegative and sum to one")
    categories = normalize_asset_categories(nav_df.columns, asset_categories)
    active = [c for c in nav_df if weights.get(c, 0) > 0]
    return _audit(weights, _monthly_returns(nav_df[active]), categories, fund_names)


def _candidate(
    candidate_id,
    weights,
    returns,
    categories,
    names,
    *,
    verified=False,
    residual=None,
    warnings=(),
):
    full = {c: float(weights.get(c, 0)) for c in categories} if weights else {}
    audit = _audit(full, returns, categories, names)
    mean = (
        float(sum(w * returns[c].mean() for c, w in weights.items() if w)) * 12
        if weights and len(returns)
        else None
    )
    return {
        "id": candidate_id,
        "method": candidate_id,
        "weights": full,
        "category_weights": aggregate_category_values(full, categories),
        "risk": audit["portfolio_annualized_volatility"],
        "return": mean,
        "optimality_verified": verified,
        "max_kkt_residual": residual,
        "macro_bucket_map": _macro_map(categories),
        "warnings": list(warnings),
        "risk_audit": audit,
    }


def build_hierarchical_correlation_candidate(
    nav_df, asset_categories, substitute_for=None, fund_names=None
):
    codes = strategic_fund_codes(nav_df.columns, substitute_for)
    categories = normalize_asset_categories(nav_df.columns, asset_categories)
    macro = _macro_map(categories)
    returns = _monthly_returns(nav_df[codes])
    buckets = {}
    for code in codes:
        buckets.setdefault(macro[code], []).append(code)
    warnings = ["other_category_present"] if "other" in buckets else []
    common = (returns, categories, fund_names or {})
    if not codes or (len(returns) < 2 and len(codes) > 1):
        return _candidate(
            "hierarchical_correlation",
            {},
            *common,
            warnings=[*warnings, "insufficient_observations"],
        )
    bucket_returns = pd.DataFrame(index=returns.index)
    within = {}
    solves = []
    for bucket, members in buckets.items():
        result = solve_correlation_erc(_correlation(returns[members]))
        within[bucket] = pd.Series(result["weights"])
        bucket_returns[bucket] = returns[members] @ within[bucket]
        solves.append(result)
    across = solve_correlation_erc(_correlation(bucket_returns))
    solves.append(across)
    weights = {
        code: float(within[macro[code]][code] * across["weights"][macro[code]])
        for code in codes
    }
    verified = (
        all(s["optimality_verified"] for s in solves)
        and min(weights.values()) > 0
        and abs(sum(weights.values()) - 1) <= 1e-12
    )
    return _candidate(
        "hierarchical_correlation",
        weights if verified else {},
        *common,
        verified=verified,
        residual=max(s["max_kkt_residual"] for s in solves),
        warnings=warnings if verified else [*warnings, "kkt_unverified"],
    )


def build_erc_reference_candidates(
    nav_df, asset_categories, substitute_for=None, fund_names=None
):
    codes = strategic_fund_codes(nav_df.columns, substitute_for)
    categories = normalize_asset_categories(nav_df.columns, asset_categories)
    macro = _macro_map(categories)
    returns = _monthly_returns(nav_df[codes])
    references = {}
    for method, subset in [
        ("erc_full_universe", codes),
        ("erc_risky_only", [c for c in codes if macro[c] != "liquidity"]),
    ]:
        common = (returns, categories, fund_names or {})
        if not subset or len(returns) < 2:
            reason = (
                "empty_risky_universe" if not subset else "insufficient_observations"
            )
            references[method] = _candidate(method, {}, *common, warnings=[reason])
            continue
        sample = returns[subset]
        cov = _covariance(sample)
        sigma = np.sqrt(np.diag(cov))
        if np.any(sigma == 0):
            references[method] = _candidate(
                method, {}, *common, warnings=["zero_variance_erc_undefined"]
            )
            continue
        # C = diag(sigma) R diag(sigma), so x_C = x_R / sigma solves
        # covariance-space ERC without introducing a volatility floor.
        result = solve_correlation_erc(_correlation(sample))
        x = pd.Series(result["weights"]) / sigma
        w = x / x.sum()
        rc = w * (cov @ w)
        residual = float(np.max(np.abs(rc / rc.sum() - 1 / len(w))))
        residual = max(result["max_kkt_residual"], residual)
        verified = result["optimality_verified"] and residual <= KKT_TOLERANCE
        references[method] = _candidate(
            method,
            w.to_dict() if verified else {},
            *common,
            verified=verified,
            residual=residual,
            warnings=[] if verified else ["kkt_unverified"],
        )
    return references


def build_target_candidates(
    nav_df, categories, substitute_for, names, minimum_variance
):
    hierarchical = build_hierarchical_correlation_candidate(
        nav_df, categories, substitute_for, names
    )
    strategic = strategic_fund_codes(nav_df.columns, substitute_for)
    returns = _monthly_returns(nav_df[strategic])
    mvo = _candidate(
        "mvo_minimum_variance",
        minimum_variance["weights"],
        returns,
        categories,
        names,
        verified=not minimum_variance.get("solver_fallback_used", False),
        warnings=["unverified_frontier"]
        if minimum_variance.get("solver_fallback_used")
        else [],
    )
    mvo["risk"] = minimum_variance["risk"]
    mvo["return"] = minimum_variance["return"]
    references = build_erc_reference_candidates(
        nav_df, categories, substitute_for, names
    )
    return {
        "default_candidate_id": hierarchical["id"],
        "candidates": {hierarchical["id"]: hierarchical, mvo["id"]: mvo, **references},
    }
