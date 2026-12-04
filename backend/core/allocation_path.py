"""Three-block piecewise-linear allocation path (L -> B -> G) and primary candidates.

Implements Tobin (1958) two-fund separation with scale-invariant Spinu (2013)
covariance-ERC inside B and G, correlation-ERC inside L, and precomputed audited grid.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

from core.candidate_metrics import (
    KKT_TOLERANCE,
    LEGACY_LIMITATION_CODES,
    LIQUIDITY,
    audit_weights,
    evaluate_portfolio_metrics,
    macro_map,
    monthly_returns,
    newey_west_mean_ci,
    sample_correlation,
    shrunk_covariance,
    solve_correlation_erc,
    spinu_gap_bound,
)
from core.classification import normalize_asset_categories
from core.execution_optimizer import strategic_fund_codes
from core.frontier import _solve_minimum_variance

__all__ = [
    "KKT_TOLERANCE",
    "LEGACY_LIMITATION_CODES",
    "LIQUIDITY",
    "PATH_STEP",
    "audit_weights",
    "build_allocation_path",
    "classify_blocks",
    "evaluate_portfolio_metrics",
    "macro_map",
    "monthly_returns",
    "newey_west_mean_ci",
    "sample_correlation",
    "shrunk_covariance",
    "solve_correlation_erc",
    "solve_covariance_erc_block",
    "solve_liquidity_block",
    "spinu_gap_bound",
]

PATH_STEP = 0.05
MULTI_ASSET_ALPHAS = (
    ("path_conservative", 0.20),
    ("path_balanced", 0.50),
    ("path_growth", 0.80),
)
DEFENSIVE_STOPS = (
    ("path_liquidity", 0.0),
    ("path_defensive_balanced", 0.5),
    ("path_bond", 1.0),
)


def classify_blocks(
    strategic_codes: Sequence[str], categories: Mapping[str, str]
) -> dict[str, list[str]]:
    if "Cash" in strategic_codes or "Cash" in categories:
        raise ValueError("independent Cash must be excluded from strategic universe")
    blocks: dict[str, list[str]] = {"L": [], "B": [], "G": []}
    for code in strategic_codes:
        category = categories[code]
        if code == "RiskFree" or category in LIQUIDITY:
            blocks["L"].append(code)
        elif category == "bond":
            blocks["B"].append(code)
        else:
            blocks["G"].append(code)
    return blocks


def _block_result(
    codes: list[str],
    method: str,
    weights: dict[str, float],
    *,
    verified: bool,
    residual: float | None,
    gap_bound: float | None,
    warnings: Sequence[str] = (),
) -> dict:
    return {
        "codes": codes,
        "method": method,
        "weights": weights,
        "optimality_verified": verified,
        "max_kkt_residual": residual,
        "gap_bound": gap_bound,
        "warnings": list(warnings),
    }


def solve_liquidity_block(codes: Sequence[str], returns: pd.DataFrame) -> dict:
    codes = list(codes)
    if not codes:
        return _block_result(
            [], "empty", {}, verified=True, residual=0.0, gap_bound=0.0
        )
    if len(codes) == 1:
        return _block_result(
            codes,
            "single_asset",
            {codes[0]: 1.0},
            verified=True,
            residual=0.0,
            gap_bound=0.0,
        )
    if len(returns) < 2:
        return _block_result(
            codes,
            "equal_weight_fallback",
            dict.fromkeys(codes, 1.0 / len(codes)),
            verified=False,
            residual=None,
            gap_bound=None,
            warnings=["insufficient_observations"],
        )
    result = solve_correlation_erc(sample_correlation(returns[codes]))
    residual = float(result["max_kkt_residual"])
    return _block_result(
        codes,
        "corr_erc",
        result["weights"],
        verified=bool(result["optimality_verified"]),
        residual=residual,
        gap_bound=spinu_gap_bound(len(codes), residual),
        warnings=[] if result["optimality_verified"] else ["kkt_unverified"],
    )


def solve_covariance_erc_block(codes: Sequence[str], returns: pd.DataFrame) -> dict:
    """Scale-invariant Spinu cov-ERC on C = 0.8S + 0.2diag(S) via x_C = D^{-1} x_R."""
    codes = list(codes)
    if not codes:
        return _block_result(
            [], "empty", {}, verified=True, residual=0.0, gap_bound=0.0
        )
    if len(codes) == 1:
        return _block_result(
            codes,
            "single_asset",
            {codes[0]: 1.0},
            verified=True,
            residual=0.0,
            gap_bound=0.0,
        )
    if len(returns) < 2:
        return _block_result(
            codes,
            "equal_weight_fallback",
            dict.fromkeys(codes, 1.0 / len(codes)),
            verified=False,
            residual=None,
            gap_bound=None,
            warnings=["insufficient_observations"],
        )
    sample = returns[codes]
    cov = shrunk_covariance(sample)
    sigma = np.sqrt(np.maximum(np.diag(cov.to_numpy(dtype=float)), 0.0))
    if np.any(sigma <= 0.0):
        fallback = solve_correlation_erc(sample_correlation(sample))
        residual = float(fallback["max_kkt_residual"])
        return _block_result(
            codes,
            "corr_erc_fallback",
            fallback["weights"],
            verified=False,
            residual=residual,
            gap_bound=spinu_gap_bound(len(codes), residual),
            warnings=["zero_variance_fallback_corr_erc"],
        )
    # C = diag(sigma) R diag(sigma) => x_C = D^{-1} x_R solves covariance-space ERC exactly.
    corr_res = solve_correlation_erc(sample_correlation(sample))
    x_r = np.array([corr_res["weights"][c] for c in codes], dtype=float)
    x_c = x_r / sigma
    w_vec = x_c / x_c.sum()
    cov_mat = cov.loc[codes, codes].to_numpy(dtype=float)
    rc = w_vec * (cov_mat @ w_vec)
    rc_sum = float(rc.sum())
    rc_residual = (
        float(np.max(np.abs(rc / rc_sum - 1.0 / len(codes))))
        if rc_sum > 0.0
        else float("inf")
    )
    corr_residual = float(corr_res["max_kkt_residual"])
    max_residual = max(corr_residual, rc_residual)
    verified = bool(
        corr_res["optimality_verified"]
        and max_residual <= KKT_TOLERANCE
        and np.all(w_vec > 0.0)
        and abs(float(w_vec.sum()) - 1.0) <= 1e-12
    )
    return _block_result(
        codes,
        "cov_erc",
        dict(zip(codes, w_vec.tolist())),
        verified=verified,
        residual=max_residual,
        gap_bound=spinu_gap_bound(len(codes), corr_residual),
        warnings=[] if verified else ["kkt_unverified"],
    )


def _blend_weights(
    w_a: Mapping[str, float], w_b: Mapping[str, float], t_weight: float
) -> dict[str, float]:
    keys = list(dict.fromkeys([*w_a.keys(), *w_b.keys()]))
    return {
        k: float((1.0 - t_weight) * w_a.get(k, 0.0) + t_weight * w_b.get(k, 0.0))
        for k in keys
    }


def _same_weights(
    w_a: Mapping[str, float], w_b: Mapping[str, float], tol: float = 1e-6
) -> bool:
    keys = set(w_a) | set(w_b)
    return all(abs(w_a.get(k, 0.0) - w_b.get(k, 0.0)) <= tol for k in keys)


def _active_block_meta(
    active_blocks: Sequence[dict], other_present: bool, uses_g: bool
) -> tuple[bool, float | None, list[str]]:
    verified = all(b["optimality_verified"] for b in active_blocks)
    residuals = [
        b["max_kkt_residual"]
        for b in active_blocks
        if b["max_kkt_residual"] is not None
    ]
    max_res = max(residuals) if residuals else None
    warns: list[str] = []
    if other_present and uses_g:
        warns.append("other_category_present")
    for blk in active_blocks:
        warns.extend(blk["warnings"])
    return verified, max_res, list(dict.fromkeys(warns))


def _package(
    pool_regime: str,
    notes: list[str],
    candidates: dict[str, dict],
    *,
    s_min: float | None,
    s_max: float | None,
    segments: list[str],
    blocks_info: dict[str, dict],
    t_len: int,
    window_start: str | None,
    window_end: str | None,
    benchmark_rate: float,
    points: list[dict],
) -> dict:
    return {
        "pool_regime": pool_regime,
        "pool_notes": notes,
        "primary_candidate_ids": list(candidates.keys()),
        "candidates": candidates,
        "allocation_path": {
            "s_min": s_min,
            "s_max": s_max,
            "step": PATH_STEP,
            "segments": segments,
            "blocks": blocks_info,
            "window_months": t_len,
            "window_start": window_start,
            "window_end": window_end,
            "benchmark_rate": float(benchmark_rate),
            "notes": notes,
            "points": points,
        },
    }


def build_allocation_path(
    nav_df: pd.DataFrame,
    asset_categories: Mapping[str, str] | None,
    substitute_for: Mapping[str, str] | None = None,
    fund_names: Mapping[str, str] | None = None,
    *,
    annual_risk_free_rate: float = 0.0,
) -> dict:
    """Build 3-block piecewise-linear path P(s), audited grid, and primary candidates."""
    categories = normalize_asset_categories(nav_df.columns, asset_categories)
    strategic = strategic_fund_codes(nav_df.columns, substitute_for)
    blocks_codes = classify_blocks(strategic, categories)
    returns = monthly_returns(nav_df[strategic]) if strategic else pd.DataFrame()
    names = fund_names or {}
    cov_cache = shrunk_covariance(returns) if len(returns) >= 2 else None
    other_present = any(categories[c] == "other" for c in blocks_codes["G"])

    t_len = int(len(returns))
    window_start = returns.index[0].strftime("%Y-%m") if t_len > 0 else None
    window_end = returns.index[-1].strftime("%Y-%m") if t_len > 0 else None
    common_meta = dict(
        t_len=t_len,
        window_start=window_start,
        window_end=window_end,
        benchmark_rate=annual_risk_free_rate,
    )

    block_l = solve_liquidity_block(blocks_codes["L"], returns)
    block_b = solve_covariance_erc_block(blocks_codes["B"], returns)
    block_g = solve_covariance_erc_block(blocks_codes["G"], returns)
    blocks_info = {"L": block_l, "B": block_b, "G": block_g}

    if not strategic:
        return _package(
            "empty",
            ["empty_universe"],
            {},
            s_min=None,
            s_max=None,
            segments=[],
            blocks_info=blocks_info,
            points=[],
            **common_meta,
        )

    has_l, has_b, has_g = (
        bool(blocks_codes["L"]),
        bool(blocks_codes["B"]),
        bool(blocks_codes["G"]),
    )

    if len(strategic) == 1:
        code = strategic[0]
        s_val = 0.0 if has_l else (1.0 if has_b else 2.0)
        seg = ["L_only"] if has_l else (["B_only"] if has_b else ["G_only"])
        warns = ["other_category_present"] if other_present else []
        eval_kw = dict(
            s=s_val,
            optimality_verified=True,
            max_kkt_residual=0.0,
            warnings=warns,
            annual_risk_free_rate=annual_risk_free_rate,
            cov_cache=cov_cache,
        )
        pt = evaluate_portfolio_metrics(
            {code: 1.0}, returns, categories, names, **eval_kw
        )
        cand = evaluate_portfolio_metrics(
            {code: 1.0},
            returns,
            categories,
            names,
            candidate_id="path_single_asset",
            method="single_asset",
            **eval_kw,
        )
        return _package(
            "single_asset",
            ["single_asset_pool"],
            {"path_single_asset": cand},
            s_min=s_val,
            s_max=s_val,
            segments=seg,
            blocks_info=blocks_info,
            points=[pt],
            **common_meta,
        )

    if t_len < 2:
        warns = (["other_category_present"] if other_present else []) + [
            "insufficient_observations"
        ]
        cand = evaluate_portfolio_metrics(
            dict.fromkeys(strategic, 1.0 / len(strategic)),
            returns,
            categories,
            names,
            s=None,
            optimality_verified=False,
            max_kkt_residual=None,
            warnings=warns,
            annual_risk_free_rate=annual_risk_free_rate,
            candidate_id="equal_weight_fallback",
            method="equal_weight_fallback",
            cov_cache=cov_cache,
        )
        return _package(
            "insufficient_observations",
            ["insufficient_observations"],
            {"equal_weight_fallback": cand},
            s_min=None,
            s_max=None,
            segments=[],
            blocks_info=blocks_info,
            points=[],
            **common_meta,
        )

    def eval_path_s(
        s_val: float, *, candidate_id: str | None = None, method: str | None = None
    ) -> dict:
        if has_l and has_b and s_val < 1.0:
            w_raw = _blend_weights(block_l["weights"], block_b["weights"], s_val)
            active = [block_l] if s_val <= 1e-12 else [block_l, block_b]
            uses_g = False
        elif not has_g:
            if has_l and has_b:
                w_raw = _blend_weights(block_l["weights"], block_b["weights"], s_val)
                active = (
                    [block_l]
                    if s_val <= 1e-12
                    else ([block_b] if s_val >= 1.0 - 1e-12 else [block_l, block_b])
                )
            else:
                blk = block_l if has_l else block_b
                w_raw, active = dict(blk["weights"]), [blk]
            uses_g = False
        elif not (has_l or has_b):
            w_raw, active, uses_g = dict(block_g["weights"]), [block_g], True
        else:
            alpha = max(0.0, min(1.0, s_val - 1.0))
            def_block = block_b if has_b else block_l
            w_raw = _blend_weights(def_block["weights"], block_g["weights"], alpha)
            if alpha <= 1e-12:
                active, uses_g = [def_block], False
            elif alpha >= 1.0 - 1e-12:
                active, uses_g = [block_g], True
            else:
                active, uses_g = [def_block, block_g], True
        verified, max_res, warns = _active_block_meta(active, other_present, uses_g)
        return evaluate_portfolio_metrics(
            w_raw,
            returns,
            categories,
            names,
            s=s_val,
            optimality_verified=verified,
            max_kkt_residual=max_res,
            warnings=warns,
            annual_risk_free_rate=annual_risk_free_rate,
            candidate_id=candidate_id,
            method=method,
            cov_cache=cov_cache,
        )

    candidates: dict[str, dict] = {}
    notes: list[str] = []

    if has_g and (has_l or has_b):
        if has_l and has_b:
            pool_regime, segments = "multi_asset_lbg", ["L_to_B", "B_to_G"]
            s_values = [round(i * PATH_STEP, 4) for i in range(41)]
            notes.append("mmf_zero_on_bg_cards")
        elif has_l:
            pool_regime, segments = "multi_asset_lg", ["L_to_G"]
            s_values = [round(1.0 + i * PATH_STEP, 4) for i in range(21)]
            notes.append("no_bond_block_lg_path")
        else:
            pool_regime, segments = "multi_asset_bg", ["B_to_G"]
            s_values = [round(1.0 + i * PATH_STEP, 4) for i in range(21)]
        points = [eval_path_s(s_val) for s_val in s_values]
        for cid, alpha in MULTI_ASSET_ALPHAS:
            candidates[cid] = eval_path_s(
                round(1.0 + alpha, 4), candidate_id=cid, method="three_block_path"
            )
    elif has_g:
        pool_regime, segments, s_values = "growth_only", ["G_only"], [2.0]
        notes.append("no_defensive_assets")
        points = [eval_path_s(2.0)]
        g_erc = eval_path_s(
            2.0, candidate_id="path_growth_erc", method=f"growth_{block_g['method']}"
        )
        candidates["path_growth_erc"] = g_erc
        g_codes = blocks_codes["G"]
        mv_sol = _solve_minimum_variance(
            shrunk_covariance(returns[g_codes]).to_numpy(dtype=float)
        )
        if mv_sol is not None:
            mv_weights, mv_gap = mv_sol
            mv_map = dict(zip(g_codes, mv_weights.tolist()))
            if not _same_weights(mv_map, g_erc["weights"]):
                mv_warns = (["other_category_present"] if other_present else []) + [
                    "minvar_concentration_notice"
                ]
                candidates["path_growth_minvar"] = evaluate_portfolio_metrics(
                    mv_map,
                    returns,
                    categories,
                    names,
                    s=None,
                    optimality_verified=True,
                    max_kkt_residual=float(mv_gap),
                    warnings=mv_warns,
                    annual_risk_free_rate=annual_risk_free_rate,
                    candidate_id="path_growth_minvar",
                    method="growth_minvar",
                    cov_cache=cov_cache,
                )
    else:
        notes.append("no_growth_assets")
        if has_l and has_b:
            pool_regime, segments = "defensive_lb", ["L_to_B"]
            s_values = [round(i * PATH_STEP, 4) for i in range(21)]
            points = [eval_path_s(s_val) for s_val in s_values]
            for cid, s_val in DEFENSIVE_STOPS:
                cand = eval_path_s(s_val, candidate_id=cid, method="three_block_path")
                if not any(
                    _same_weights(cand["weights"], prev["weights"])
                    for prev in candidates.values()
                ):
                    candidates[cid] = cand
        elif has_l:
            pool_regime, segments, s_values = "defensive_l_only", ["L_only"], [0.0]
            notes.append("single_defensive_block")
            points = [eval_path_s(0.0)]
            candidates["path_liquidity"] = eval_path_s(
                0.0,
                candidate_id="path_liquidity",
                method=f"liquidity_{block_l['method']}",
            )
        else:
            pool_regime, segments, s_values = "defensive_b_only", ["B_only"], [1.0]
            notes.append("single_defensive_block")
            points = [eval_path_s(1.0)]
            candidates["path_bond"] = eval_path_s(
                1.0, candidate_id="path_bond", method=f"bond_{block_b['method']}"
            )

    return _package(
        pool_regime,
        notes,
        candidates,
        s_min=float(min(s_values)),
        s_max=float(max(s_values)),
        segments=segments,
        blocks_info=blocks_info,
        points=points,
        **common_meta,
    )
