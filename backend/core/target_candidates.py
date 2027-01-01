"""Three-block allocation path (L -> B -> G) and strategic/legacy target candidates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pandas as pd

from core.domain import normalize_asset_categories
from core.erc import (
    KKT_TOLERANCE,
    LIQUIDITY,
    _solve_cov_erc,
    bartlett_hac_variance,
    calculate_candidate_risk_audit,
    detect_duplicate_exposures,
    evaluate_portfolio_metrics,
    macro_map,
    monthly_returns,
    newey_west_mean_ci,
    sample_correlation,
    shrunk_covariance,
    solve_correlation_erc,
    spinu_gap_bound,
)
from core.execution_optimizer import strategic_fund_codes
from core.frontier import _solve_minimum_variance

__all__ = [
    "KKT_TOLERANCE",
    "bartlett_hac_variance",
    "build_allocation_path",
    "build_erc_reference_candidates",
    "build_hierarchical_correlation_candidate",
    "build_target_candidates",
    "calculate_candidate_risk_audit",
    "classify_blocks",
    "detect_duplicate_exposures",
    "evaluate_portfolio_metrics",
    "newey_west_mean_ci",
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
LEGACY_LIMITATION_CODES = {
    "hierarchical_correlation": "legacy_vol_blind_flat_buckets",
    "mvo_minimum_variance": "legacy_collapses_to_lowest_vol",
    "erc_full_universe": "legacy_unlevered_cash_collapse",
    "erc_risky_only": "legacy_unlevered_bond_collapse",
}


def classify_blocks(
    strategic_codes: Sequence[str], categories: Mapping[str, str]
) -> dict[str, list[str]]:
    if "Cash" in strategic_codes or "Cash" in categories:
        raise ValueError("independent Cash must be excluded from strategic universe")
    blocks: dict[str, list[str]] = {"L": [], "B": [], "G": []}
    for code in strategic_codes:
        cat = categories[code]
        blocks[
            "L"
            if code == "RiskFree" or cat in LIQUIDITY
            else ("B" if cat == "bond" else "G")
        ].append(code)
    return blocks


def _solve_block(codes: Sequence[str], returns: pd.DataFrame, *, use_cov: bool) -> dict:
    codes = list(codes)

    def blk(method, weights, verified, residual, gap_bound, warnings=()):
        return {
            "codes": codes,
            "method": method,
            "weights": weights,
            "optimality_verified": verified,
            "max_kkt_residual": residual,
            "gap_bound": gap_bound,
            "warnings": list(warnings),
        }

    if not codes:
        return blk("empty", {}, True, 0.0, 0.0)
    if len(codes) == 1:
        return blk("single_asset", {codes[0]: 1.0}, True, 0.0, 0.0)
    if len(returns) < 2:
        return blk(
            "equal_weight_fallback",
            dict.fromkeys(codes, 1.0 / len(codes)),
            False,
            None,
            None,
            ["insufficient_observations"],
        )
    sample = returns[codes]
    if use_cov:
        w, max_res, c_res, ok = _solve_cov_erc(sample)
        if w is not None:
            return blk(
                "cov_erc",
                w,
                ok,
                max_res,
                spinu_gap_bound(len(codes), c_res),
                [] if ok else ["kkt_unverified"],
            )
        fb = solve_correlation_erc(sample_correlation(sample))
        r_val = float(fb["max_kkt_residual"])
        return blk(
            "corr_erc_fallback",
            fb["weights"],
            False,
            r_val,
            spinu_gap_bound(len(codes), r_val),
            ["zero_variance_fallback_corr_erc"],
        )
    res = solve_correlation_erc(sample_correlation(sample))
    r_val = float(res["max_kkt_residual"])
    return blk(
        "corr_erc",
        res["weights"],
        bool(res["optimality_verified"]),
        r_val,
        spinu_gap_bound(len(codes), r_val),
        [] if res["optimality_verified"] else ["kkt_unverified"],
    )


def solve_liquidity_block(codes: Sequence[str], returns: pd.DataFrame) -> dict:
    return _solve_block(codes, returns, use_cov=False)


def solve_covariance_erc_block(codes: Sequence[str], returns: pd.DataFrame) -> dict:
    return _solve_block(codes, returns, use_cov=True)


def _same(wa: Mapping[str, float], wb: Mapping[str, float], tol: float = 1e-6) -> bool:
    return all(abs(wa.get(k, 0.0) - wb.get(k, 0.0)) <= tol for k in set(wa) | set(wb))


def _prep(nav_df, asset_categories, substitute_for, fund_names):
    codes = strategic_fund_codes(nav_df.columns, substitute_for)
    cats = normalize_asset_categories(nav_df.columns, asset_categories)
    rets = monthly_returns(nav_df[codes]) if codes else pd.DataFrame()
    return codes, cats, rets, fund_names or {}


def build_allocation_path(
    nav_df: pd.DataFrame,
    asset_categories: Mapping[str, str] | None,
    substitute_for: Mapping[str, str] | None = None,
    fund_names: Mapping[str, str] | None = None,
    *,
    annual_risk_free_rate: float = 0.0,
) -> dict:
    strategic, categories, returns, names = _prep(
        nav_df, asset_categories, substitute_for, fund_names
    )
    bc = classify_blocks(strategic, categories)
    t_len = int(len(returns))
    cov_cache = shrunk_covariance(returns) if t_len >= 2 else None
    other_g = any(categories[c] == "other" for c in bc["G"])
    blks = {
        "L": solve_liquidity_block(bc["L"], returns),
        "B": solve_covariance_erc_block(bc["B"], returns),
        "G": solve_covariance_erc_block(bc["G"], returns),
    }

    def ev(w, **kw):
        return evaluate_portfolio_metrics(
            w,
            returns,
            categories,
            names,
            annual_risk_free_rate=annual_risk_free_rate,
            cov_cache=cov_cache,
            **kw,
        )

    def pkg(regime, notes, cands, *, s_min=None, s_max=None, segments=(), points=()):
        return {
            "pool_regime": regime,
            "pool_notes": list(notes),
            "primary_candidate_ids": list(cands),
            "candidates": cands,
            "allocation_path": {
                "s_min": s_min,
                "s_max": s_max,
                "step": PATH_STEP,
                "segments": list(segments),
                "blocks": blks,
                "window_months": t_len,
                "window_start": returns.index[0].strftime("%Y-%m") if t_len else None,
                "window_end": returns.index[-1].strftime("%Y-%m") if t_len else None,
                "benchmark_rate": float(annual_risk_free_rate),
                "notes": list(notes),
                "points": list(points),
            },
        }

    if not strategic:
        return pkg("empty", ["empty_universe"], {})
    has_l, has_b, has_g = bool(bc["L"]), bool(bc["B"]), bool(bc["G"])
    other_w = ["other_category_present"] if other_g else []
    if len(strategic) == 1:
        s_val, seg = (
            (0.0, "L_only")
            if has_l
            else ((1.0, "B_only") if has_b else (2.0, "G_only"))
        )
        w = {strategic[0]: 1.0}
        kw = dict(
            s=s_val, optimality_verified=True, max_kkt_residual=0.0, warnings=other_w
        )
        return pkg(
            "single_asset",
            ["single_asset_pool"],
            {
                "path_single_asset": ev(
                    w, candidate_id="path_single_asset", method="single_asset", **kw
                )
            },
            s_min=s_val,
            s_max=s_val,
            segments=[seg],
            points=[ev(w, **kw)],
        )
    if t_len < 2:
        cand = ev(
            dict.fromkeys(strategic, 1.0 / len(strategic)),
            warnings=[*other_w, "insufficient_observations"],
            candidate_id="equal_weight_fallback",
            method="equal_weight_fallback",
        )
        return pkg(
            "insufficient_observations",
            ["insufficient_observations"],
            {"equal_weight_fallback": cand},
        )

    def eval_s(sv: float, *, cid: str | None = None, method: str | None = None) -> dict:
        if has_l and has_b and (sv < 1.0 or not has_g):
            a_key, b_key, t = "L", "B", max(0.0, min(1.0, sv))
        elif has_g and (has_l or has_b):
            a_key, b_key, t = ("B" if has_b else "L"), "G", max(0.0, min(1.0, sv - 1.0))
        else:
            only = "G" if has_g else ("L" if has_l else "B")
            a_key, b_key, t = only, only, 0.0
        ba, bb = blks[a_key], blks[b_key]
        w_raw = (
            dict(ba["weights"])
            if a_key == b_key
            else {
                k: float(
                    (1.0 - t) * ba["weights"].get(k, 0.0)
                    + t * bb["weights"].get(k, 0.0)
                )
                for k in dict.fromkeys([*ba["weights"], *bb["weights"]])
            }
        )
        active = (
            [ba]
            if (a_key == b_key or t <= 1e-12)
            else ([bb] if t >= 1.0 - 1e-12 else [ba, bb])
        )
        residuals = [
            b["max_kkt_residual"] for b in active if b["max_kkt_residual"] is not None
        ]
        warns = (other_w if blks["G"] in active else []) + [
            w for b in active for w in b["warnings"]
        ]
        return ev(
            w_raw,
            s=sv,
            optimality_verified=all(b["optimality_verified"] for b in active),
            max_kkt_residual=max(residuals) if residuals else None,
            warnings=warns,
            candidate_id=cid,
            method=method,
        )

    cands: dict[str, dict] = {}
    if has_g and (has_l or has_b):
        regime, segs, s_vals, notes = (
            (
                "multi_asset_lbg",
                ["L_to_B", "B_to_G"],
                [round(i * PATH_STEP, 4) for i in range(41)],
                ["mmf_zero_on_bg_cards"],
            )
            if has_l and has_b
            else (
                "multi_asset_lg",
                ["L_to_G"],
                [round(1.0 + i * PATH_STEP, 4) for i in range(21)],
                ["no_bond_block_lg_path"],
            )
            if has_l
            else (
                "multi_asset_bg",
                ["B_to_G"],
                [round(1.0 + i * PATH_STEP, 4) for i in range(21)],
                [],
            )
        )
        cands = {
            cid: eval_s(round(1.0 + alpha, 4), cid=cid, method="three_block_path")
            for cid, alpha in MULTI_ASSET_ALPHAS
        }
    elif has_g:
        regime, segs, s_vals, notes = (
            "growth_only",
            ["G_only"],
            [2.0],
            ["no_defensive_assets"],
        )
        cands["path_growth_erc"] = eval_s(
            2.0, cid="path_growth_erc", method=f"growth_{blks['G']['method']}"
        )
        if (
            mv := _solve_minimum_variance(
                shrunk_covariance(returns[bc["G"]]).to_numpy(dtype=float)
            )
        ) is not None:
            mv_map = dict(zip(bc["G"], mv[0].tolist()))
            if not _same(mv_map, cands["path_growth_erc"]["weights"]):
                cands["path_growth_minvar"] = ev(
                    mv_map,
                    optimality_verified=True,
                    max_kkt_residual=float(mv[1]),
                    warnings=[*other_w, "minvar_concentration_notice"],
                    candidate_id="path_growth_minvar",
                    method="growth_minvar",
                )
    elif has_l and has_b:
        regime, segs, s_vals, notes = (
            "defensive_lb",
            ["L_to_B"],
            [round(i * PATH_STEP, 4) for i in range(21)],
            ["no_growth_assets"],
        )
        for cid, sv in DEFENSIVE_STOPS:
            cand = eval_s(sv, cid=cid, method="three_block_path")
            if not any(
                _same(cand["weights"], prev["weights"]) for prev in cands.values()
            ):
                cands[cid] = cand
    else:
        key, cid, sv, regime, seg, pref = (
            ("L", "path_liquidity", 0.0, "defensive_l_only", "L_only", "liquidity")
            if has_l
            else ("B", "path_bond", 1.0, "defensive_b_only", "B_only", "bond")
        )
        segs, s_vals, notes = (
            [seg],
            [sv],
            ["no_growth_assets", "single_defensive_block"],
        )
        cands[cid] = eval_s(sv, cid=cid, method=f"{pref}_{blks[key]['method']}")

    return pkg(
        regime,
        notes,
        cands,
        s_min=float(min(s_vals)),
        s_max=float(max(s_vals)),
        segments=segs,
        points=[eval_s(sv) for sv in s_vals],
    )


def _legacy_cand(
    cid,
    weights,
    returns,
    cats,
    names,
    *,
    verified=False,
    residual=None,
    warnings=(),
    rf=0.0,
    cov_cache=None,
):
    payload = evaluate_portfolio_metrics(
        weights,
        returns,
        cats,
        names,
        optimality_verified=verified,
        max_kkt_residual=residual,
        warnings=warnings,
        annual_risk_free_rate=rf,
        candidate_id=cid,
        method=cid,
        cov_cache=cov_cache,
    )
    if cid in LEGACY_LIMITATION_CODES:
        payload["legacy_limitation_code"] = LEGACY_LIMITATION_CODES[cid]
    return payload


def build_hierarchical_correlation_candidate(
    nav_df,
    asset_categories,
    substitute_for=None,
    fund_names=None,
    *,
    annual_risk_free_rate=0.0,
):
    codes, cats, rets, names = _prep(
        nav_df, asset_categories, substitute_for, fund_names
    )
    macro = macro_map(cats)
    buckets: dict[str, list[str]] = {}
    for c in codes:
        buckets.setdefault(macro[c], []).append(c)
    warns = ["other_category_present"] if "other" in buckets else []
    if not codes or (len(rets) < 2 and len(codes) > 1):
        return _legacy_cand(
            "hierarchical_correlation",
            {},
            rets,
            cats,
            names,
            warnings=[*warns, "insufficient_observations"],
            rf=annual_risk_free_rate,
        )
    bucket_rets, within, solves = pd.DataFrame(index=rets.index), {}, []
    for bucket, members in buckets.items():
        res = solve_correlation_erc(sample_correlation(rets[members]))
        within[bucket] = pd.Series(res["weights"])
        bucket_rets[bucket] = rets[members] @ within[bucket]
        solves.append(res)
    across = solve_correlation_erc(sample_correlation(bucket_rets))
    solves.append(across)
    weights = {
        c: float(within[macro[c]][c] * across["weights"][macro[c]]) for c in codes
    }
    ok = (
        all(s["optimality_verified"] for s in solves)
        and min(weights.values()) > 0
        and abs(sum(weights.values()) - 1) <= 1e-12
    )
    return _legacy_cand(
        "hierarchical_correlation",
        weights if ok else {},
        rets,
        cats,
        names,
        verified=ok,
        residual=max(s["max_kkt_residual"] for s in solves),
        warnings=warns if ok else [*warns, "kkt_unverified"],
        rf=annual_risk_free_rate,
    )


def build_erc_reference_candidates(
    nav_df,
    asset_categories,
    substitute_for=None,
    fund_names=None,
    *,
    annual_risk_free_rate=0.0,
):
    codes, cats, rets, names = _prep(
        nav_df, asset_categories, substitute_for, fund_names
    )
    macro = macro_map(cats)
    cov_cache = shrunk_covariance(rets) if len(rets) >= 2 else None
    refs = {}
    for method, subset in (
        ("erc_full_universe", codes),
        ("erc_risky_only", [c for c in codes if macro[c] != "liquidity"]),
    ):
        if not subset or len(rets) < 2:
            w, ok, res, warns = (
                {},
                False,
                None,
                ["empty_risky_universe" if not subset else "insufficient_observations"],
            )
        else:
            sol, max_res, _, ok = _solve_cov_erc(rets[subset])
            w, res, warns = (
                (sol if ok else {}, max_res, [] if ok else ["kkt_unverified"])
                if sol is not None
                else ({}, None, ["zero_variance_erc_undefined"])
            )
        refs[method] = _legacy_cand(
            method,
            w,
            rets,
            cats,
            names,
            verified=ok,
            residual=res,
            warnings=warns,
            rf=annual_risk_free_rate,
            cov_cache=cov_cache,
        )
    return refs


def build_target_candidates(
    nav_df,
    categories,
    substitute_for,
    names,
    minimum_variance,
    *,
    annual_risk_free_rate=0.0,
):
    common = (nav_df, categories, substitute_for, names)
    kw = {"annual_risk_free_rate": annual_risk_free_rate}
    path_bundle = build_allocation_path(*common, **kw)
    hierarchical = build_hierarchical_correlation_candidate(*common, **kw)
    _, cats, rets, norm_names = _prep(*common)
    mvo = _legacy_cand(
        "mvo_minimum_variance",
        minimum_variance["weights"],
        rets,
        cats,
        norm_names,
        verified=not minimum_variance.get("solver_fallback_used", False),
        warnings=["unverified_frontier"]
        if minimum_variance.get("solver_fallback_used")
        else [],
        rf=annual_risk_free_rate,
        cov_cache=shrunk_covariance(rets) if len(rets) >= 2 else None,
    )
    mvo.update(risk=minimum_variance["risk"], **{"return": minimum_variance["return"]})
    refs = build_erc_reference_candidates(*common, **kw)
    return {
        "default_candidate_id": None,
        **{
            k: path_bundle[k]
            for k in (
                "pool_regime",
                "pool_notes",
                "primary_candidate_ids",
                "candidates",
                "allocation_path",
            )
        },
        "legacy_candidates": {hierarchical["id"]: hierarchical, mvo["id"]: mvo, **refs},
    }
