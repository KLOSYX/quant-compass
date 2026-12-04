"""Strategic target candidates, legacy reference comparisons, and risk attribution."""

from itertools import combinations

import numpy as np
import pandas as pd

from core.allocation_path import (
    KKT_TOLERANCE,
    LEGACY_LIMITATION_CODES,
    LIQUIDITY,
    audit_weights as _audit,
    build_allocation_path,
    evaluate_portfolio_metrics,
    macro_map as _macro_map,
    monthly_returns as _monthly_returns,
    sample_correlation as _correlation,
    shrunk_covariance as _covariance,
    solve_correlation_erc,
)
from core.classification import normalize_asset_categories
from core.execution_optimizer import strategic_fund_codes

__all__ = [
    "KKT_TOLERANCE",
    "LIQUIDITY",
    "build_erc_reference_candidates",
    "build_hierarchical_correlation_candidate",
    "build_target_candidates",
    "calculate_candidate_risk_audit",
    "detect_duplicate_exposures",
    "solve_correlation_erc",
]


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
    annual_risk_free_rate=0.0,
    cov_cache=None,
):
    payload = evaluate_portfolio_metrics(
        weights,
        returns,
        categories,
        names,
        s=None,
        optimality_verified=verified,
        max_kkt_residual=residual,
        warnings=warnings,
        annual_risk_free_rate=annual_risk_free_rate,
        candidate_id=candidate_id,
        method=candidate_id,
        cov_cache=cov_cache,
    )
    limitation = LEGACY_LIMITATION_CODES.get(candidate_id)
    if limitation is not None:
        payload["legacy_limitation_code"] = limitation
    return payload


def build_hierarchical_correlation_candidate(
    nav_df,
    asset_categories,
    substitute_for=None,
    fund_names=None,
    *,
    annual_risk_free_rate=0.0,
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
            annual_risk_free_rate=annual_risk_free_rate,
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
        annual_risk_free_rate=annual_risk_free_rate,
    )


def build_erc_reference_candidates(
    nav_df,
    asset_categories,
    substitute_for=None,
    fund_names=None,
    *,
    annual_risk_free_rate=0.0,
):
    codes = strategic_fund_codes(nav_df.columns, substitute_for)
    categories = normalize_asset_categories(nav_df.columns, asset_categories)
    macro = _macro_map(categories)
    returns = _monthly_returns(nav_df[codes])
    cov_cache = _covariance(returns) if len(returns) >= 2 else None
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
            references[method] = _candidate(
                method,
                {},
                *common,
                warnings=[reason],
                annual_risk_free_rate=annual_risk_free_rate,
                cov_cache=cov_cache,
            )
            continue
        sample = returns[subset]
        cov = _covariance(sample)
        sigma = np.sqrt(np.diag(cov))
        if np.any(sigma == 0):
            references[method] = _candidate(
                method,
                {},
                *common,
                warnings=["zero_variance_erc_undefined"],
                annual_risk_free_rate=annual_risk_free_rate,
                cov_cache=cov_cache,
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
            annual_risk_free_rate=annual_risk_free_rate,
            cov_cache=cov_cache,
        )
    return references


def build_target_candidates(
    nav_df,
    categories,
    substitute_for,
    names,
    minimum_variance,
    *,
    annual_risk_free_rate=0.0,
):
    path_bundle = build_allocation_path(
        nav_df,
        categories,
        substitute_for,
        names,
        annual_risk_free_rate=annual_risk_free_rate,
    )
    hierarchical = build_hierarchical_correlation_candidate(
        nav_df,
        categories,
        substitute_for,
        names,
        annual_risk_free_rate=annual_risk_free_rate,
    )
    strategic = strategic_fund_codes(nav_df.columns, substitute_for)
    returns = _monthly_returns(nav_df[strategic])
    cov_cache = _covariance(returns) if len(returns) >= 2 else None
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
        annual_risk_free_rate=annual_risk_free_rate,
        cov_cache=cov_cache,
    )
    mvo["risk"] = minimum_variance["risk"]
    mvo["return"] = minimum_variance["return"]
    references = build_erc_reference_candidates(
        nav_df,
        categories,
        substitute_for,
        names,
        annual_risk_free_rate=annual_risk_free_rate,
    )
    legacy_candidates = {
        hierarchical["id"]: hierarchical,
        mvo["id"]: mvo,
        **references,
    }
    return {
        "default_candidate_id": None,
        "pool_regime": path_bundle["pool_regime"],
        "pool_notes": path_bundle["pool_notes"],
        "primary_candidate_ids": path_bundle["primary_candidate_ids"],
        "candidates": path_bundle["candidates"],
        "legacy_candidates": legacy_candidates,
        "allocation_path": path_bundle["allocation_path"],
    }
