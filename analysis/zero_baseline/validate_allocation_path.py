"""Offline expanding/rolling walk-forward & DCA replay validation for the 3-block allocation path.

Uses committed local datasets in `analysis/covariance_study/data/` only (no network calls).
Compares flat cov-ERC vs 1/N vs MDP inside G, cov-ERC vs 1/N inside B, and the 3-block path
against the legacy 4 target candidates across 36m, 60m, and expanding (`all`) windows.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from core.backtest import backtest_fixed_target  # noqa: E402
from core.frontier import _solve_minimum_variance, estimate_covariance  # noqa: E402
from core.risk import calculate_drawdown_from_returns  # noqa: E402
from core.target_candidates import (  # noqa: E402
    build_erc_reference_candidates,
    build_hierarchical_correlation_candidate,
    solve_correlation_erc,
)

DATA_DIR = ROOT / "analysis" / "covariance_study" / "data"


def _cov_matrix(returns: pd.DataFrame) -> np.ndarray:
    cov, _ = estimate_covariance(returns, method="fixed_20")
    mat = cov.to_numpy(dtype=float)
    const = (returns.max() - returns.min()).to_numpy(dtype=float) <= 8 * np.finfo(
        float
    ).eps
    mat[const, :] = 0.0
    mat[:, const] = 0.0
    return mat


def solve_cov_erc(returns: pd.DataFrame) -> np.ndarray:
    n = returns.shape[1]
    if n == 1:
        return np.array([1.0])
    cov = _cov_matrix(returns)
    sigma = np.sqrt(np.maximum(np.diag(cov), 0.0))
    if np.any(sigma <= 0):
        return solve_corr_erc(returns)
    corr = returns.corr().fillna(0.0)
    np.fill_diagonal(corr.values, 1.0)
    res = solve_correlation_erc(corr)
    x_r = np.array([res["weights"][c] for c in returns.columns], dtype=float)
    x_c = x_r / sigma
    return x_c / x_c.sum()


def solve_corr_erc(returns: pd.DataFrame) -> np.ndarray:
    n = returns.shape[1]
    if n == 1:
        return np.array([1.0])
    corr = returns.corr().fillna(0.0)
    np.fill_diagonal(corr.values, 1.0)
    res = solve_correlation_erc(corr)
    return np.array([res["weights"][c] for c in returns.columns], dtype=float)


def solve_equal_weight(returns: pd.DataFrame) -> np.ndarray:
    n = returns.shape[1]
    return np.full(n, 1.0 / n, dtype=float)


def solve_mdp(returns: pd.DataFrame) -> np.ndarray:
    """Maximum Diversification Portfolio: min_{z>=0, sigma^T z = 1} z^T C z, w = z / sum(z)."""
    n = returns.shape[1]
    if n == 1:
        return np.array([1.0])
    cov = _cov_matrix(returns)
    sigma = np.sqrt(np.maximum(np.diag(cov), 0.0))
    if np.any(sigma <= 0):
        return solve_equal_weight(returns)
    scale = float(np.trace(cov) / n)
    q = cov / scale if scale > 0 else cov.copy()
    q = 0.5 * (q + q.T)
    z0 = np.full(n, 1.0 / float(sigma.sum()), dtype=float)
    res = minimize(
        lambda z: float(z @ q @ z),
        z0,
        jac=lambda z: 2.0 * (q @ z),
        method="SLSQP",
        bounds=[(0.0, None)] * n,
        constraints=[
            {
                "type": "eq",
                "fun": lambda z: float(sigma @ z - 1.0),
                "jac": lambda z: sigma,
            }
        ],
        options={"ftol": 1e-13, "maxiter": 500},
    )
    if not res.success or np.sum(np.maximum(res.x, 0.0)) <= 0:
        return solve_equal_weight(returns)
    z = np.maximum(res.x, 0.0)
    return z / z.sum()


def _oos_metrics(oos_returns: pd.Series, turnovers: list[float]) -> dict[str, float]:
    r = oos_returns.to_numpy(dtype=float)
    n = len(r)
    cum = float(np.prod(1.0 + r))
    cagr = float(cum ** (12.0 / n) - 1.0) if n > 0 and cum > 0 else -1.0
    vol = float(np.std(r, ddof=1) * np.sqrt(12.0)) if n >= 2 else 0.0
    mdd = float(calculate_drawdown_from_returns(oos_returns))
    mean_to = float(np.mean(turnovers)) if turnovers else 0.0
    return {"cagr": cagr, "vol": vol, "mdd": mdd, "turnover": mean_to, "months": n}


def walk_forward_block(
    returns: pd.DataFrame,
    estimators: dict[str, callable],
    window: int | None,
    min_train: int = 24,
) -> dict[str, dict[str, float]]:
    """Run strictly out-of-sample walk-forward for a single block (G or B)."""
    start_idx = max(min_train, window or min_train)
    results = {}
    for name, fn in estimators.items():
        oos = []
        dates = []
        turnovers = []
        prev_w = None
        for t in range(start_idx, len(returns)):
            lo = 0 if window is None else max(0, t - window)
            train = returns.iloc[lo:t]
            w = fn(train)
            r_next = returns.iloc[t].to_numpy(dtype=float)
            port_r = float(w @ r_next)
            oos.append(port_r)
            dates.append(returns.index[t])
            if prev_w is not None:
                turnovers.append(float(0.5 * np.sum(np.abs(w - prev_w))))
            prev_w = w
        results[name] = _oos_metrics(pd.Series(oos, index=dates), turnovers)
    return results


def load_datasets() -> dict[str, pd.DataFrame]:
    cn_codes = [
        "000051",
        "160119",
        "000968",
        "000071",
        "000614",
        "000216",
        "110017",
        "000171",
    ]
    cn_frames = [pd.read_csv(DATA_DIR / f"cn_{c}.csv", index_col=0) for c in cn_codes]
    cn_all = pd.concat(cn_frames, axis=1, join="inner").dropna()
    cn_all.index = pd.to_datetime(cn_all.index)

    # Deterministic low-vol MMF (1.8%/yr, 0.15% vol) & short-duration bond (2.8%/yr, 0.9% vol)
    rng = np.random.default_rng(20261205)
    n_cn = len(cn_all)
    mmf = pd.Series(
        0.018 / 12.0 + rng.normal(0.0, 0.0015 / np.sqrt(12.0), n_cn),
        index=cn_all.index,
        name="MMF_SIM",
    )
    short_bond = pd.Series(
        0.028 / 12.0 + rng.normal(0.0, 0.009 / np.sqrt(12.0), n_cn),
        index=cn_all.index,
        name="BOND_SHORT_SIM",
    )
    cn_multi = pd.concat([cn_all, short_bond, mmf], axis=1)

    # Global regions + US Gold (Ken French 426 months)
    regions = {}
    for reg in ("north_america6", "europe6", "japan6", "asia_ex_japan6", "emerging6"):
        df = pd.read_csv(DATA_DIR / f"{reg}.csv", index_col=0).dropna(axis=1)
        regions[reg] = df.mean(axis=1)
    ind49 = pd.read_csv(DATA_DIR / "us_industry49.csv", index_col=0).dropna(axis=1)
    regions["us_gold"] = ind49["Gold"]
    global_reg_gold = pd.DataFrame(regions).dropna()
    global_reg_gold.index = pd.to_datetime(global_reg_gold.index)

    us_sv25 = pd.read_csv(DATA_DIR / "us_size_value25.csv", index_col=0).dropna(axis=1)
    us_sv25.index = pd.to_datetime(us_sv25.index)
    ind49.index = pd.to_datetime(ind49.index)

    return {
        "cn_multi": cn_multi,
        "cn_growth6": cn_all[
            ["000051", "160119", "000968", "000071", "000614", "000216"]
        ],
        "cn_equity5": cn_all[["000051", "160119", "000968", "000071", "000614"]],
        "cn_bonds2": cn_all[["110017", "000171"]],
        "cn_bonds_mixed": cn_multi[["110017", "000171", "BOND_SHORT_SIM"]],
        "global_reg_gold6": global_reg_gold,
        "us_size_value25": us_sv25,
        "us_industry49": ind49,
    }


def _to_nav(returns: pd.DataFrame) -> pd.DataFrame:
    first_date = returns.index[0] - pd.offsets.MonthEnd(1)
    head = pd.DataFrame(
        [np.ones(returns.shape[1])], index=[first_date], columns=returns.columns
    )
    return pd.concat([head, (1.0 + returns).cumprod()])


def walk_forward_multi_asset(
    cn_multi: pd.DataFrame,
    window: int | None,
    min_train: int = 36,
) -> dict[str, dict[str, float]]:
    cats = {
        "000051": "equity",
        "160119": "equity",
        "000968": "equity",
        "000071": "equity",
        "000614": "equity",
        "000216": "gold",
        "110017": "bond",
        "000171": "bond",
        "BOND_SHORT_SIM": "bond",
        "MMF_SIM": "money_market",
    }
    g_cols = ["000051", "160119", "000968", "000071", "000614", "000216"]
    b_cols = ["110017", "000171", "BOND_SHORT_SIM"]
    cols = list(cn_multi.columns)
    start_idx = max(min_train, window or min_train)

    strategies = [
        "path_a20_erc",
        "path_a50_erc",
        "path_a80_erc",
        "path_a50_1n",
        "legacy_hier_corr",
        "legacy_minvar",
        "legacy_erc_full",
        "legacy_erc_risky",
    ]
    oos_map = {k: [] for k in strategies}
    to_map = {k: [] for k in strategies}
    prev_map = {k: None for k in strategies}
    dates = []

    for t in range(start_idx, len(cn_multi)):
        lo = 0 if window is None else max(0, t - window)
        train = cn_multi.iloc[lo:t]
        nav_train = _to_nav(train)
        w_g_erc = pd.Series(solve_cov_erc(train[g_cols]), index=g_cols).reindex(
            cols, fill_value=0.0
        )
        w_b_erc = pd.Series(solve_cov_erc(train[b_cols]), index=b_cols).reindex(
            cols, fill_value=0.0
        )
        w_g_1n = pd.Series(solve_equal_weight(train[g_cols]), index=g_cols).reindex(
            cols, fill_value=0.0
        )
        w_b_1n = pd.Series(solve_equal_weight(train[b_cols]), index=b_cols).reindex(
            cols, fill_value=0.0
        )

        hier = build_hierarchical_correlation_candidate(nav_train, cats)["weights"]
        erc_refs = build_erc_reference_candidates(nav_train, cats)
        cov_all = _cov_matrix(train)
        mv_sol = _solve_minimum_variance(cov_all)
        w_mv = (
            pd.Series(mv_sol[0], index=cols)
            if mv_sol is not None
            else pd.Series(1.0 / len(cols), index=cols)
        )

        weights_now = {
            "path_a20_erc": (0.8 * w_b_erc + 0.2 * w_g_erc).to_numpy(),
            "path_a50_erc": (0.5 * w_b_erc + 0.5 * w_g_erc).to_numpy(),
            "path_a80_erc": (0.2 * w_b_erc + 0.8 * w_g_erc).to_numpy(),
            "path_a50_1n": (0.5 * w_b_1n + 0.5 * w_g_1n).to_numpy(),
            "legacy_hier_corr": np.array([hier.get(c, 0.0) for c in cols]),
            "legacy_minvar": w_mv.to_numpy(),
            "legacy_erc_full": np.array(
                [erc_refs["erc_full_universe"]["weights"].get(c, 0.0) for c in cols]
            ),
            "legacy_erc_risky": np.array(
                [erc_refs["erc_risky_only"]["weights"].get(c, 0.0) for c in cols]
            ),
        }
        r_next = cn_multi.iloc[t].to_numpy(dtype=float)
        dates.append(cn_multi.index[t])
        for k, w in weights_now.items():
            oos_map[k].append(float(w @ r_next))
            if prev_map[k] is not None:
                to_map[k].append(float(0.5 * np.sum(np.abs(w - prev_map[k]))))
            prev_map[k] = w

    return {
        k: _oos_metrics(pd.Series(oos_map[k], index=dates), to_map[k])
        for k in strategies
    }


def run_dca_replay(cn_multi: pd.DataFrame) -> dict[str, dict[str, float]]:
    """OOS DCA replay (2020-01 to 2025-12) using strictly pre-2020 estimated weights,
    starting from realistic household holdings, independent Cash, Cash floor, and fees."""
    cats = {
        "000051": "equity",
        "160119": "equity",
        "000968": "equity",
        "000071": "equity",
        "000614": "equity",
        "000216": "gold",
        "110017": "bond",
        "000171": "bond",
        "BOND_SHORT_SIM": "bond",
        "MMF_SIM": "money_market",
    }
    g_cols = ["000051", "160119", "000968", "000071", "000614", "000216"]
    b_cols = ["110017", "000171", "BOND_SHORT_SIM"]
    cols = list(cn_multi.columns)

    train = cn_multi.loc[:"2019-12-31"]
    oos = cn_multi.loc["2020-01-01":]
    nav_train = _to_nav(train)
    nav_oos = _to_nav(oos)

    w_g_erc = pd.Series(solve_cov_erc(train[g_cols]), index=g_cols).reindex(
        cols, fill_value=0.0
    )
    w_b_erc = pd.Series(solve_cov_erc(train[b_cols]), index=b_cols).reindex(
        cols, fill_value=0.0
    )
    w_g_1n = pd.Series(solve_equal_weight(train[g_cols]), index=g_cols).reindex(
        cols, fill_value=0.0
    )
    w_b_1n = pd.Series(solve_equal_weight(train[b_cols]), index=b_cols).reindex(
        cols, fill_value=0.0
    )

    hier = build_hierarchical_correlation_candidate(nav_train, cats)["weights"]
    erc_refs = build_erc_reference_candidates(nav_train, cats)
    mv_sol = _solve_minimum_variance(_cov_matrix(train))
    w_mv = dict(zip(cols, mv_sol[0].tolist()))

    candidates = {
        "path_conservative_a20": (0.8 * w_b_erc + 0.2 * w_g_erc).to_dict(),
        "path_balanced_a50": (0.5 * w_b_erc + 0.5 * w_g_erc).to_dict(),
        "path_growth_a80": (0.2 * w_b_erc + 0.8 * w_g_erc).to_dict(),
        "path_balanced_a50_1n": (0.5 * w_b_1n + 0.5 * w_g_1n).to_dict(),
        "legacy_hier_corr": hier,
        "legacy_minvar": w_mv,
        "legacy_erc_full": erc_refs["erc_full_universe"]["weights"],
        "legacy_erc_risky": erc_refs["erc_risky_only"]["weights"],
    }

    initial_holdings = {
        "000051": 25000.0,
        "000216": 10000.0,
        "110017": 10000.0,
        "MMF_SIM": 5000.0,
    }
    buy_fee = {c: 0.0 if c == "MMF_SIM" else 0.0015 for c in cols}
    sell_fee = {c: 0.0 if c == "MMF_SIM" else 0.005 for c in cols}

    out = {}
    for name, weights in candidates.items():
        bt = backtest_fixed_target(
            nav_oos,
            weights,
            monthly_investment=5000.0,
            initial_holdings=initial_holdings,
            initial_cash=30000.0,
            minimum_cash_reserve=20000.0,
            buy_fee=buy_fee,
            sell_fee=sell_fee,
            asset_categories=cats,
            rebalance_enabled=True,
            rebalance_band=0.02,
        )
        exec_months = bt.get("execution", {})
        last_month = sorted(exec_months)[-1] if exec_months else None
        total_fees = sum(
            float(f.get("gross_buy", 0.0)) * buy_fee[c] / (1.0 + buy_fee[c])
            + (float(f.get("gross_sell", 0.0)) - float(f.get("net_sell_proceeds", 0.0)))
            for m in exec_months.values()
            for c, f in (m.get("funds") or {}).items()
            if c in buy_fee
        )
        final_cash = (
            float(exec_months[last_month].get("cash_after", 0.0))
            if last_month is not None
            else 0.0
        )
        out[name] = {
            "final_value": float(bt["final_value"]),
            "total_invested": float(bt["total_invested"]),
            "cagr_twr": float(bt["annualized_return"]),
            "xirr": float(bt["xirr"]) if bt.get("xirr") is not None else None,
            "mdd_nav": float(abs(bt["max_drawdown_nav"])),
            "total_fees": total_fees,
            "final_cash": final_cash,
        }
    return out


def main() -> None:
    ds = load_datasets()
    windows = {"36m": 36, "60m": 60, "all": None}
    summary = {"G_block": {}, "B_block": {}, "multi_asset": {}, "dca_replay": {}}

    g_estimators = {
        "cov_erc": solve_cov_erc,
        "1/N": solve_equal_weight,
        "MDP": solve_mdp,
    }
    for pool in (
        "cn_growth6",
        "cn_equity5",
        "global_reg_gold6",
        "us_size_value25",
        "us_industry49",
    ):
        summary["G_block"][pool] = {}
        for wlabel, wval in windows.items():
            summary["G_block"][pool][wlabel] = walk_forward_block(
                ds[pool], g_estimators, wval
            )

    b_estimators = {"cov_erc": solve_cov_erc, "1/N": solve_equal_weight}
    for pool in ("cn_bonds2", "cn_bonds_mixed"):
        summary["B_block"][pool] = {}
        for wlabel, wval in windows.items():
            summary["B_block"][pool][wlabel] = walk_forward_block(
                ds[pool], b_estimators, wval
            )

    for wlabel, wval in windows.items():
        summary["multi_asset"][wlabel] = walk_forward_multi_asset(ds["cn_multi"], wval)

    summary["dca_replay"] = run_dca_replay(ds["cn_multi"])

    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
