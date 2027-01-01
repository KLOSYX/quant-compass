"""Independent numerical proofs, algebraic identities, invariances, and edge-pool tests
for the 3-block piecewise-linear allocation path P(s)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import t as student_t

from core.target_candidates import (
    KKT_TOLERANCE,
    build_allocation_path,
    newey_west_mean_ci,
    shrunk_covariance,
    solve_covariance_erc_block,
    spinu_gap_bound,
)
from core.target_candidates import build_target_candidates


def _make_nav(returns_df: pd.DataFrame) -> pd.DataFrame:
    start = returns_df.index[0] - pd.offsets.MonthEnd(1)
    head = pd.DataFrame(
        [np.ones(returns_df.shape[1])], index=[start], columns=returns_df.columns
    )
    return pd.concat([head, (1.0 + returns_df).cumprod()])


@pytest.fixture
def rich_pool():
    """Realistic multi-asset pool with L (MMF + RiskFree), B (short + long bond),
    and G (3 equities + gold + commodity)."""
    rng = np.random.default_rng(20261205)
    dates = pd.date_range("2021-01-31", periods=48, freq="ME")
    mkt = rng.normal(0.005, 0.045, len(dates))
    rets = pd.DataFrame(
        {
            "MMF": 0.0015 + rng.normal(0.0, 0.0004, len(dates)),
            "RiskFree": np.full(len(dates), 0.0012),
            "B_SHORT": 0.0023 + rng.normal(0.0, 0.0025, len(dates)),
            "B_LONG": 0.0035 + rng.normal(0.0, 0.024, len(dates)),
            "EQ_CN": 0.6 * mkt + rng.normal(0.003, 0.035, len(dates)),
            "EQ_US": 0.7 * mkt + rng.normal(0.006, 0.030, len(dates)),
            "EQ_DIV": 0.5 * mkt + rng.normal(0.004, 0.025, len(dates)),
            "GOLD": rng.normal(0.005, 0.035, len(dates)),
            "COMM": rng.normal(0.003, 0.048, len(dates)),
        },
        index=dates,
    )
    cats = {
        "MMF": "money_market",
        "RiskFree": "cash_equivalent",
        "B_SHORT": "bond",
        "B_LONG": "bond",
        "EQ_CN": "equity",
        "EQ_US": "equity",
        "EQ_DIV": "equity",
        "GOLD": "gold",
        "COMM": "commodity",
    }
    return _make_nav(rets), rets, cats


def test_kkt_gap_bound_rc_equality_and_constraints(rich_pool):
    nav, rets, cats = rich_pool
    bundle = build_allocation_path(nav, cats)
    path = bundle["allocation_path"]
    assert bundle["pool_regime"] == "multi_asset_lbg"
    assert bundle["primary_candidate_ids"] == [
        "path_conservative",
        "path_balanced",
        "path_growth",
    ]
    assert path["s_min"] == 0.0 and path["s_max"] == 2.0 and path["step"] == 0.05
    assert len(path["points"]) == 41

    # Verify per-block KKT <= 1e-8, strong-convexity gap bound, and RC equality
    for blk_name in ("L", "B", "G"):
        blk = path["blocks"][blk_name]
        assert blk["optimality_verified"]
        assert blk["max_kkt_residual"] <= KKT_TOLERANCE
        n = len(blk["codes"])
        assert blk["gap_bound"] <= spinu_gap_bound(n, KKT_TOLERANCE) + 1e-24
        w = np.array([blk["weights"][c] for c in blk["codes"]])
        assert np.all(w > 0) and abs(w.sum() - 1.0) <= 1e-12

    for blk_name in ("B", "G"):
        blk = path["blocks"][blk_name]
        codes = blk["codes"]
        cov = shrunk_covariance(rets[codes]).to_numpy(dtype=float)
        w = np.array([blk["weights"][c] for c in codes])
        rc = w * (cov @ w)
        assert np.max(np.abs(rc / rc.sum() - 1.0 / len(codes))) <= KKT_TOLERANCE

    # Verify every point satisfies w>=0, sum(w)=1, growth_share=alpha, stress linearity
    for pt in path["points"]:
        w_vals = np.array(list(pt["weights"].values()), dtype=float)
        assert np.all(w_vals >= 0.0)
        assert abs(w_vals.sum() - 1.0) <= 1e-12
        expected_alpha = max(0.0, pt["s"] - 1.0)
        g_sum = sum(
            pt["weights"][c]
            for c, cat in cats.items()
            if cat in ("equity", "gold", "commodity", "other")
        )
        assert abs(g_sum - expected_alpha) <= 1e-12
        assert abs(pt["growth_share"] - expected_alpha) <= 1e-12
        assert pt["growth_down_15"]["loss_per_100k"] == pytest.approx(
            15000.0 * expected_alpha, abs=1e-10
        )
        audit_g15 = [
            sc
            for sc in pt["risk_audit"]["deterministic_stress_scenarios"]
            if sc["id"] == "growth_down_15"
        ]
        assert len(audit_g15) == 1
        assert audit_g15[0]["loss_per_100k"] == pytest.approx(
            15000.0 * expected_alpha, abs=1e-10
        )

    # Verify MMF & RiskFree are 0% on the 3 primary B-G cards, note present
    assert "mmf_zero_on_bg_cards" in bundle["pool_notes"]
    for cid, alpha in [
        ("path_conservative", 0.20),
        ("path_balanced", 0.50),
        ("path_growth", 0.80),
    ]:
        cand = bundle["candidates"][cid]
        assert cand["growth_share"] == pytest.approx(alpha, abs=1e-12)
        assert cand["weights"]["MMF"] == 0.0 and cand["weights"]["RiskFree"] == 0.0
        assert cand["growth_down_15"]["loss_per_100k"] == pytest.approx(
            15000.0 * alpha, abs=1e-10
        )


def test_exact_variance_identity_and_continuity_at_s1(rich_pool):
    nav, rets, cats = rich_pool
    bundle = build_allocation_path(nav, cats)
    path = bundle["allocation_path"]
    cols = list(rets.columns)
    cov_ann = 12.0 * shrunk_covariance(rets).loc[cols, cols].to_numpy(dtype=float)

    w_l = np.array([path["blocks"]["L"]["weights"].get(c, 0.0) for c in cols])
    w_b = np.array([path["blocks"]["B"]["weights"].get(c, 0.0) for c in cols])
    w_g = np.array([path["blocks"]["G"]["weights"].get(c, 0.0) for c in cols])
    var_b = float(w_b @ cov_ann @ w_b)
    var_g = float(w_g @ cov_ann @ w_g)
    cov_bg = float(w_b @ cov_ann @ w_g)

    by_s = {pt["s"]: pt for pt in path["points"]}
    for s_val, pt in by_s.items():
        if s_val >= 1.0:
            alpha = s_val - 1.0
            expected_var = (
                (1.0 - alpha) ** 2 * var_b
                + 2.0 * alpha * (1.0 - alpha) * cov_bg
                + (alpha**2) * var_g
            )
            assert pt["volatility"] ** 2 == pytest.approx(
                expected_var, rel=1e-12, abs=1e-14
            )

    # Path continuity at s = 1.0: both left (0.95 -> 1.0) and right (1.05 -> 1.0) match w_B
    w_at_1 = np.array([by_s[1.0]["weights"][c] for c in cols])
    w_095 = np.array([by_s[0.95]["weights"][c] for c in cols])
    w_105 = np.array([by_s[1.05]["weights"][c] for c in cols])
    assert w_at_1 == pytest.approx(w_b, abs=1e-14)
    assert w_095 == pytest.approx(0.05 * w_l + 0.95 * w_b, abs=1e-14)
    assert w_105 == pytest.approx(0.95 * w_b + 0.05 * w_g, abs=1e-14)


def test_permutation_scale_and_label_invariance(rich_pool):
    nav, rets, cats = rich_pool
    base = build_allocation_path(nav, cats)
    base_bal = base["candidates"]["path_balanced"]["weights"]
    base_g = base["allocation_path"]["blocks"]["G"]["weights"]
    base_b = base["allocation_path"]["blocks"]["B"]["weights"]

    # 1. Permutation invariance
    perm = list(reversed(nav.columns))
    perm_res = build_allocation_path(nav[perm], {c: cats[c] for c in perm})
    for c in nav.columns:
        assert perm_res["candidates"]["path_balanced"]["weights"][c] == pytest.approx(
            base_bal[c], abs=1e-12
        )

    # 2. Scale invariance of cov-ERC in B and G under r -> k * r
    scaled_rets = rets * 2.5
    scaled_g = solve_covariance_erc_block(
        ["EQ_CN", "EQ_US", "EQ_DIV", "GOLD", "COMM"], scaled_rets
    )
    scaled_b = solve_covariance_erc_block(["B_SHORT", "B_LONG"], scaled_rets)
    for c, w in base_g.items():
        assert scaled_g["weights"][c] == pytest.approx(w, abs=1e-12)
    for c, w in base_b.items():
        assert scaled_b["weights"][c] == pytest.approx(w, abs=1e-12)

    # 3. Label invariance inside G (relabeling equity/gold/commodity/other leaves w_G unchanged)
    relabeled = {
        **cats,
        "EQ_CN": "commodity",
        "EQ_US": "other",
        "GOLD": "equity",
        "COMM": "gold",
    }
    relabel_res = build_allocation_path(nav, relabeled)
    for c, w in base_g.items():
        assert relabel_res["allocation_path"]["blocks"]["G"]["weights"][
            c
        ] == pytest.approx(w, abs=1e-14)
    assert (
        "other_category_present"
        in relabel_res["candidates"]["path_balanced"]["warnings"]
    )


def test_substitute_dedupe_cash_exclusion_and_riskfree_in_L(rich_pool):
    nav, _, cats = rich_pool
    nav_sub = nav.assign(EQ_COPY=nav["EQ_CN"])
    nav_sub.loc[nav_sub.index[:20], "EQ_COPY"] = np.nan
    cats_sub = {**cats, "EQ_COPY": "equity"}

    base = build_allocation_path(nav, cats)
    linked = build_allocation_path(
        nav_sub, cats_sub, substitute_for={"EQ_COPY": "EQ_CN"}
    )
    assert (
        linked["allocation_path"]["window_months"]
        == base["allocation_path"]["window_months"]
    )
    for cid in base["primary_candidate_ids"]:
        assert linked["candidates"][cid]["weights"]["EQ_COPY"] == 0.0
        for c in nav.columns:
            assert linked["candidates"][cid]["weights"][c] == pytest.approx(
                base["candidates"][cid]["weights"][c], abs=1e-14
            )
    assert "RiskFree" in base["allocation_path"]["blocks"]["L"]["codes"]
    assert "RiskFree" not in base["allocation_path"]["blocks"]["B"]["codes"]
    assert "RiskFree" not in base["allocation_path"]["blocks"]["G"]["codes"]
    assert "Cash" not in base["candidates"]["path_balanced"]["weights"]

    # Cash explicitly rejected if smuggled into nav
    with pytest.raises(ValueError, match="Cash"):
        build_allocation_path(nav.assign(Cash=1.0), {**cats, "Cash": "cash_equivalent"})


def test_newey_west_ci_oracle_and_autocorrelation_widening():
    # T < 3 -> (None, None)
    assert newey_west_mean_ci([0.01, 0.02]) == (None, None)
    assert newey_west_mean_ci([]) == (None, None)

    # Independent oracle check on positively autocorrelated AR(1) series
    rng = np.random.default_rng(7)
    t_len = 48
    eps = rng.normal(0.0, 0.01, t_len)
    r = np.zeros(t_len)
    r[0] = 0.003 + eps[0]
    for i in range(1, t_len):
        r[i] = 0.003 + 0.7 * (r[i - 1] - 0.003) + eps[i]

    lo, hi = newey_west_mean_ci(r)
    assert lo is not None and hi is not None
    ann_mean = 12.0 * float(np.mean(r))
    assert lo < ann_mean < hi
    assert (hi - ann_mean) == pytest.approx(ann_mean - lo, abs=1e-12)

    # Compare against iid Student-t half-width: positive AR(1) MUST widen NW CI
    iid_se = 12.0 * float(np.std(r, ddof=1) / np.sqrt(t_len))
    t_crit = float(student_t.ppf(0.975, df=t_len - 1))
    assert (hi - ann_mean) > t_crit * iid_se

    # Exact manual NW calculation check
    u = r - np.mean(r)
    lag = int(np.floor(4.0 * ((t_len / 100.0) ** (2.0 / 9.0))))
    assert lag == 3
    omega = float(np.dot(u, u) / t_len)
    for ell in range(1, lag + 1):
        omega += (
            2.0 * (1.0 - ell / (lag + 1.0)) * float(np.dot(u[ell:], u[:-ell]) / t_len)
        )
    se_expected = 12.0 * np.sqrt(omega * (t_len / (t_len - 1.0)) / t_len)
    assert hi == pytest.approx(ann_mean + t_crit * se_expected, abs=1e-13)


def test_edge_pools_all_regimes_and_zero_variance_fallback(rich_pool):
    nav, rets, cats = rich_pool

    # 1. B = empty (L + G) -> single L-G segment, 21 points, 3 cards
    lg_cols = ["MMF", "RiskFree", "EQ_CN", "EQ_US", "GOLD"]
    lg = build_allocation_path(nav[lg_cols], {c: cats[c] for c in lg_cols})
    assert lg["pool_regime"] == "multi_asset_lg"
    assert lg["allocation_path"]["segments"] == ["L_to_G"]
    assert len(lg["allocation_path"]["points"]) == 21
    assert lg["primary_candidate_ids"] == [
        "path_conservative",
        "path_balanced",
        "path_growth",
    ]
    assert lg["candidates"]["path_balanced"]["growth_share"] == pytest.approx(0.50)

    # 2. L = empty (B + G) -> single B-G segment, 21 points, 3 cards
    bg_cols = ["B_SHORT", "B_LONG", "EQ_CN", "GOLD"]
    bg = build_allocation_path(nav[bg_cols], {c: cats[c] for c in bg_cols})
    assert bg["pool_regime"] == "multi_asset_bg"
    assert len(bg["allocation_path"]["points"]) == 21
    assert bg["primary_candidate_ids"] == [
        "path_conservative",
        "path_balanced",
        "path_growth",
    ]

    # 3. G-only -> {path_growth_erc, path_growth_minvar} + note
    g_cols = ["EQ_CN", "EQ_US", "GOLD"]
    g_only = build_allocation_path(nav[g_cols], {c: cats[c] for c in g_cols})
    assert g_only["pool_regime"] == "growth_only"
    assert g_only["primary_candidate_ids"] == ["path_growth_erc", "path_growth_minvar"]
    assert "no_defensive_assets" in g_only["pool_notes"]
    assert g_only["candidates"]["path_growth_erc"]["optimality_verified"]
    assert g_only["candidates"]["path_growth_minvar"]["optimality_verified"]
    assert (
        g_only["candidates"]["path_growth_minvar"]["volatility"]
        <= g_only["candidates"]["path_growth_erc"]["volatility"] + 1e-10
    )

    # G-only dedupe when 2 identical-variance assets yield identical ERC & MinVar
    sym_rets = pd.DataFrame(
        {
            "A": [0.02, -0.02, 0.03, -0.03, 0.01, -0.01],
            "B": [-0.02, 0.02, -0.03, 0.03, -0.01, 0.01],
        },
        index=pd.date_range("2024-01-31", periods=6, freq="ME"),
    )
    g_dedupe = build_allocation_path(
        _make_nav(sym_rets), {"A": "equity", "B": "equity"}
    )
    assert g_dedupe["primary_candidate_ids"] == ["path_growth_erc"]

    # 4. D-only (L + B) -> s in {0, 0.5, 1}, 21 points, 3 cards
    d_cols = ["MMF", "B_SHORT", "B_LONG"]
    d_lb = build_allocation_path(nav[d_cols], {c: cats[c] for c in d_cols})
    assert d_lb["pool_regime"] == "defensive_lb"
    assert len(d_lb["allocation_path"]["points"]) == 21
    assert d_lb["primary_candidate_ids"] == [
        "path_liquidity",
        "path_defensive_balanced",
        "path_bond",
    ]
    assert "no_growth_assets" in d_lb["pool_notes"]

    # 5. D-only single block (L only and B only) -> 1 card each
    l_only = build_allocation_path(
        nav[["MMF", "RiskFree"]], {"MMF": "money_market", "RiskFree": "cash_equivalent"}
    )
    assert l_only["pool_regime"] == "defensive_l_only"
    assert l_only["primary_candidate_ids"] == ["path_liquidity"]
    assert "single_defensive_block" in l_only["pool_notes"]

    b_only = build_allocation_path(
        nav[["B_SHORT", "B_LONG"]], {"B_SHORT": "bond", "B_LONG": "bond"}
    )
    assert b_only["pool_regime"] == "defensive_b_only"
    assert b_only["primary_candidate_ids"] == ["path_bond"]

    # 6. Single strategic asset -> 1 card
    single = build_allocation_path(nav[["EQ_CN"]], {"EQ_CN": "equity"})
    assert single["pool_regime"] == "single_asset"
    assert single["primary_candidate_ids"] == ["path_single_asset"]
    assert single["candidates"]["path_single_asset"]["weights"] == {"EQ_CN": 1.0}

    # 7. T < 2 -> equal_weight_fallback, optimality_verified=False, CI=None
    short_nav = nav[["B_SHORT", "EQ_CN"]].iloc[:2]  # 1 return observation
    t1 = build_allocation_path(short_nav, {"B_SHORT": "bond", "EQ_CN": "equity"})
    assert t1["pool_regime"] == "insufficient_observations"
    assert t1["primary_candidate_ids"] == ["equal_weight_fallback"]
    fb = t1["candidates"]["equal_weight_fallback"]
    assert not fb["optimality_verified"]
    assert fb["weights"] == {"B_SHORT": 0.5, "EQ_CN": 0.5}
    assert fb["mean_ci_low"] is None and fb["mean_ci_high"] is None

    # 8. T = 2 -> path works, CI is None because T < 3
    t2_nav = nav[["B_SHORT", "EQ_CN"]].iloc[:3]  # 2 return observations
    t2 = build_allocation_path(t2_nav, {"B_SHORT": "bond", "EQ_CN": "equity"})
    assert t2["pool_regime"] == "multi_asset_bg"
    assert t2["candidates"]["path_balanced"]["mean_ci_low"] is None
    assert t2["candidates"]["path_balanced"]["mean_ci_high"] is None

    # 9. Zero-variance asset inside G and inside B -> corr-ERC fallback, optimality_verified=False, warning
    zv_nav = nav.copy()
    zv_nav["EQ_CN"] = 1.0
    zv = build_allocation_path(zv_nav, cats)
    assert zv["allocation_path"]["blocks"]["G"]["method"] == "corr_erc_fallback"
    assert not zv["allocation_path"]["blocks"]["G"]["optimality_verified"]
    assert (
        "zero_variance_fallback_corr_erc"
        in zv["candidates"]["path_balanced"]["warnings"]
    )
    assert not zv["candidates"]["path_balanced"]["optimality_verified"]
    # Pure L point (s=0) does not use G, so remains verified!
    assert zv["allocation_path"]["points"][0]["optimality_verified"]

    zv_b_nav = nav.copy()
    zv_b_nav["B_SHORT"] = 1.0
    zv_b = build_allocation_path(zv_b_nav, cats)
    assert zv_b["allocation_path"]["blocks"]["B"]["method"] == "corr_erc_fallback"
    assert not zv_b["allocation_path"]["blocks"]["B"]["optimality_verified"]
    assert (
        "zero_variance_fallback_corr_erc"
        in zv_b["candidates"]["path_balanced"]["warnings"]
    )
    assert not zv_b["candidates"]["path_balanced"]["optimality_verified"]
    # Pure G endpoint (s=2.0) does not use B, so remains verified!
    assert zv_b["allocation_path"]["points"][-1]["optimality_verified"]

    # 10. build_target_candidates wrapper preserves legacy_candidates and default_candidate_id=None
    wrapped = build_target_candidates(
        nav,
        cats,
        {},
        {},
        {"weights": {"MMF": 1.0}, "risk": 0.002, "return": 0.018},
        annual_risk_free_rate=0.015,
    )
    assert wrapped["default_candidate_id"] is None
    assert set(wrapped["legacy_candidates"]) == {
        "hierarchical_correlation",
        "mvo_minimum_variance",
        "erc_full_universe",
        "erc_risky_only",
    }
    assert wrapped["allocation_path"]["benchmark_rate"] == 0.015
