"""Covariance estimation, certified convex QP frontier, shrinkage ablation, and frontier walk-forward."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

import numpy as np
import pandas as pd
from scipy.optimize import linprog, minimize

from core.domain import (
    COVARIANCE_SHRINKAGE,
    DEFAULT_CVAR_CONFIDENCE,
    MIN_COVARIANCE_ABLATION_SEGMENT_MONTHS,
    MIN_WALK_FORWARD_TRAIN_MONTHS,
)
from core.risk import (
    get_frontier_initial_guess,
    normalize_weights,
    summarize_monthly_returns,
)

CovarianceMethod = Literal["sample", "fixed_20", "ledoit_wolf"]


def estimate_covariance(
    monthly_returns: pd.DataFrame,
    method: CovarianceMethod = "fixed_20",
) -> tuple[pd.DataFrame, float]:
    """Estimate covariance and return the applied shrinkage intensity."""
    clean = (
        monthly_returns.astype(float)
        .replace([np.inf, -np.inf], np.nan)
        .dropna(how="any")
    )
    columns = list(monthly_returns.columns)
    result = pd.DataFrame(0.0, index=columns, columns=columns)
    risky_cols = [c for c in columns if c != "RiskFree"]
    if clean.empty or not risky_cols:
        return result, 0.0

    risky = clean[risky_cols]
    empirical = risky.cov()
    if method == "sample":
        shrunk, intensity = empirical, 0.0
    elif method == "fixed_20":
        target = pd.DataFrame(
            np.diag(np.diag(empirical.values)), index=risky_cols, columns=risky_cols
        )
        shrunk, intensity = (
            (1 - COVARIANCE_SHRINKAGE) * empirical + COVARIANCE_SHRINKAGE * target,
            COVARIANCE_SHRINKAGE,
        )
    elif method == "ledoit_wolf":
        vals = risky.to_numpy(dtype=float)
        vals -= vals.mean(axis=0, keepdims=True)
        n, p = vals.shape
        emp = vals.T @ vals / max(n, 1)
        mu = float(np.trace(emp) / p)
        delta = float(np.sum((emp - mu * np.eye(p)) ** 2) / p)
        sq = vals**2
        beta = min(
            max(float(np.sum(sq.T @ sq / max(n, 1) - emp**2) / max(p * n, 1)), 0.0),
            delta,
        )
        intensity = float(beta / delta) if delta > 1e-18 else 0.0
        shrunk = pd.DataFrame(
            (1 - intensity) * emp + intensity * mu * np.eye(p),
            index=risky_cols,
            columns=risky_cols,
        )
    else:
        raise ValueError(f"unsupported covariance method: {method}")

    result.loc[risky_cols, risky_cols] = shrunk
    return result, float(intensity)


def append_frontier_stability_warnings(
    warnings: list[str],
    df_nav: pd.DataFrame,
    fund_fees: Mapping[str, float] | None = None,
) -> None:
    risky_df = df_nav.drop(columns=["RiskFree"], errors="ignore")
    if risky_df.columns.empty:
        return
    warnings.append(
        "有效前沿权重仍基于全样本静态估计；前沿 Walk-forward 只诊断基础篮子，不能替代完整可执行策略的样本外对比。"
    )
    if len(risky_df) < 24:
        warnings.append("样本少于24个月，前沿权重稳定性较弱。")
        return
    mid = len(df_nav) // 2
    halves = [
        calculate_efficient_frontier(part, fund_fees)
        for part in (df_nav, df_nav.iloc[:mid], df_nav.iloc[mid:])
    ]
    if not all(halves):
        return
    w1, w2 = (
        normalize_weights(f[len(f) // 2]["weights"], list(f[len(f) // 2]["weights"]))
        for f in halves[1:]
    )
    drift = float((w1 - w2).abs().sum() / 2)
    if drift >= 0.20:
        warnings.append(
            f"前沿中位点在前后半样本的权重漂移约为 {drift * 100:.1f}%，说明基础配置对时间窗口较敏感。"
        )


def _solve_minimum_variance(covariance, means=None, minimum_return=None, initial=None):
    """Long-only convex QP validated by a first-order Frank-Wolfe global gap bound."""
    cov = np.asarray(covariance, dtype=float)
    size = len(cov)
    if size == 0 or not np.isfinite(cov).all():
        return None
    scale = float(np.trace(cov) / size)
    q = cov / scale if scale > 0 else cov.copy()
    q = (q + q.T) / 2
    if np.linalg.eigvalsh(q).min() < -1e-10:
        return None

    bounds = [(0.0, 1.0)] * size
    vector = floor = None
    if minimum_return is not None:
        means = np.asarray(means, dtype=float)
        spread = float(np.ptp(means))
        if spread > 0:
            vector = (means - means.min()) / spread
            floor = float((minimum_return - means.min()) / spread)
            if floor > 1 + 1e-10:
                return None
            if floor >= 1 - 1e-12:
                bounds = [(0.0, 1.0 if v >= 1 - 1e-12 else 0.0) for v in vector]
                vector = None
        elif minimum_return > float(means[0]) + 1e-12:
            return None

    lp_kwargs = dict(
        A_eq=np.ones((1, size)),
        b_eq=[1.0],
        bounds=bounds,
        A_ub=None if vector is None else -vector.reshape(1, -1),
        b_ub=None if vector is None else [-floor],
        method="highs",
    )
    feasible = linprog(np.zeros(size), **lp_kwargs)
    if not feasible.success:
        return None

    def is_feasible(w):
        return (
            np.isfinite(w).all()
            and abs(w.sum() - 1) <= 1e-8
            and all(lo - 1e-9 <= v <= hi + 1e-9 for v, (lo, hi) in zip(w, bounds))
            and (vector is None or w @ vector >= floor - 1e-8)
        )

    start = (
        np.asarray(initial)
        if initial is not None and is_feasible(np.asarray(initial))
        else feasible.x
    )
    constraints = [
        {"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: np.ones(size)}
    ]
    if vector is not None:
        constraints.append(
            {
                "type": "ineq",
                "fun": lambda w: w @ vector - floor,
                "jac": lambda w: vector,
            }
        )

    for attempt in range(3):
        if attempt == 2:
            start = feasible.x
        ans = minimize(
            lambda w: float(w @ q @ w),
            start,
            jac=lambda w: 2 * q @ w,
            method="SLSQP",
            bounds=bounds,
            constraints=constraints,
            options={"ftol": 1e-14, "maxiter": 1000},
        )
        if ans.success:
            w = np.asarray(ans.x, dtype=float)
            if is_feasible(w):
                w = np.maximum(w, 0)
                w /= w.sum()
                if is_feasible(w):
                    grad = 2 * q @ w
                    cert = linprog(grad, **lp_kwargs)
                    if cert.success:
                        gap = max(0.0, float(grad @ w - cert.fun))
                        if gap <= 1e-7:
                            return w, gap
        cand = getattr(ans, "x", None)
        if cand is not None and is_feasible(np.asarray(cand)):
            start = np.asarray(cand)
    return None


def calculate_efficient_frontier(
    df: pd.DataFrame,
    fund_fees: Mapping[str, float] | None = None,
    *,
    covariance_method: CovarianceMethod = "fixed_20",
) -> list[dict]:
    """Historical mean/variance frontier, not a forecast or trading policy."""
    returns = (
        df.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan).dropna()
    )
    if (
        len(returns) < 2
        and not (list(df.columns) == ["RiskFree"] and len(returns) >= 1)
    ) or not len(df.columns):
        raise ValueError("At least two complete return observations are required")
    means = returns.mean().to_numpy(dtype=float)
    matrix = estimate_covariance(returns, covariance_method)[0].to_numpy(dtype=float)
    columns = list(df.columns)
    initial = get_frontier_initial_guess(columns)

    def make_point(w, fraction, gap=None):
        return {
            "risk": float(np.sqrt(max(0.0, w @ matrix @ w) * 12)),
            "return": float(w @ means * 12),
            "weights": dict(zip(columns, w.tolist())),
            "return_basis": "historical_arithmetic_mean",
            "forecast_available": False,
            "estimation_observations": len(returns),
            "frontier_fraction": float(fraction),
            "solver_optimality_gap": gap,
            "max_asset_weight": float(w.max()),
        }

    minimum = _solve_minimum_variance(matrix, initial=initial)
    if minimum is None:
        fallback = make_point(initial, 0)
        fallback.update(
            solver_fallback_used=True, solver_status="no_verified_frontier_solution"
        )
        return [fallback]

    weights, gap = minimum
    min_ret, max_ret = float(weights @ means), float(means.max())
    points = [make_point(weights, 0, gap)]
    if max_ret - min_ret <= 1e-12:
        return points
    rejected = 0
    for frac in np.linspace(0, 1, 20)[1:]:
        sol = _solve_minimum_variance(
            matrix, means, min_ret + frac * (max_ret - min_ret), weights
        )
        if sol is None:
            rejected += 1
            continue
        weights, gap = sol
        points.append(make_point(weights, frac, gap))
    for item in points:
        item["rejected_frontier_points"] = rejected
    return points


def _minimum_variance_weights(
    train_returns: pd.DataFrame, covariance_method: CovarianceMethod
) -> tuple[pd.Series, float]:
    cov, intensity = estimate_covariance(train_returns, covariance_method)
    cols = list(train_returns.columns)
    sol = _solve_minimum_variance(
        cov.to_numpy(), initial=get_frontier_initial_guess(cols)
    )
    if sol is None:
        raise ValueError("Covariance diagnostic solver did not pass optimality checks")
    return pd.Series(sol[0], index=cols, dtype=float), intensity


def _evaluate_covariance_segment(
    df_nav: pd.DataFrame, method: CovarianceMethod, min_train_months: int
) -> dict:
    risky = df_nav.drop(columns=["RiskFree"], errors="ignore")
    if len(risky.columns) < 2 or len(risky) <= min_train_months:
        return {"status": "insufficient_data", "observations": 0}
    returns = risky.pct_change().dropna()
    realized, drifts, intensities = [], [], []
    prev_w = None
    for split in range(min_train_months, len(risky)):
        train_ret = risky.iloc[:split].pct_change().dropna()
        if len(train_ret) < 2:
            continue
        try:
            w, intensity = _minimum_variance_weights(train_ret, method)
        except ValueError:
            return {"status": "solver_failed", "observations": len(realized)}
        realized.append(float((returns.iloc[split - 1] * w).sum()))
        intensities.append(intensity)
        if prev_w is not None:
            drifts.append(float((w - prev_w).abs().sum() / 2))
        prev_w = w
    if not realized:
        return {"status": "insufficient_data", "observations": 0}
    stats = summarize_monthly_returns(realized)
    avg_drift = float(np.mean(drifts)) if drifts else 0.0
    return {
        "status": "ok",
        "observations": stats["observations"],
        "annualized_return": stats["annualized_return"],
        "annualized_volatility": stats["annualized_volatility"],
        "sharpe": stats["sharpe"],
        "max_drawdown": stats["max_drawdown"],
        "average_weight_drift": avg_drift,
        "weight_stability": float(max(0.0, 1.0 - avg_drift)),
        "average_shrinkage_intensity": float(np.mean(intensities)),
    }


def evaluate_covariance_shrinkage_ablation(
    df_nav: pd.DataFrame, *, min_train_months: int = MIN_WALK_FORWARD_TRAIN_MONTHS
) -> dict:
    mid = len(df_nav) // 2
    segments = {
        "full_sample": df_nav,
        "first_half": df_nav.iloc[:mid],
        "second_half": df_nav.iloc[mid:],
    }
    return {
        "default_method": "fixed_20",
        "candidate_method": "ledoit_wolf",
        "promotion_status": "descriptive_only",
        "auto_switched": False,
        "selection_rule": "no_automatic_promotion",
        "segments": {
            name: {
                m: _evaluate_covariance_segment(seg, m, min_train_months)
                for m in ("fixed_20", "ledoit_wolf")
            }
            for name, seg in segments.items()
        },
    }


def calculate_frontier_walk_forward_metrics(
    df_nav: pd.DataFrame,
    fund_fees: Mapping[str, float] | None = None,
    *,
    min_train_months: int = MIN_WALK_FORWARD_TRAIN_MONTHS,
    cvar_confidence: float = DEFAULT_CVAR_CONFIDENCE,
    annual_risk_free_rate: float | None = None,
) -> list[dict]:
    full = calculate_efficient_frontier(df_nav, fund_fees)
    if not full:
        return []
    returns = df_nav.pct_change().fillna(0)
    buckets = [{"rets": [], "excess": [], "drifts": []} for _ in full]
    eval_dates: list[str] = []
    prev_weights: list[pd.Series | None] = [None] * len(full)
    monthly_rf = (
        (1 + annual_risk_free_rate) ** (1 / 12) - 1
        if annual_risk_free_rate is not None
        else 0.0
    )

    for split in range(min_train_months, len(df_nav)):
        train_f = calculate_efficient_frontier(df_nav.iloc[:split], fund_fees)
        if not train_f or any(p.get("solver_fallback_used") for p in train_f):
            continue
        eval_dates.append(df_nav.index[split].strftime("%Y-%m-%d"))
        next_ret = returns.iloc[split]
        period_rf = (
            float(next_ret["RiskFree"])
            if annual_risk_free_rate is None and "RiskFree" in next_ret.index
            else monthly_rf
        )
        for idx, pt in enumerate(full):
            if len(train_f) == 1 or len(full) == 1:
                ti = min(idx, len(train_f) - 1)
            else:
                q = pt.get("frontier_fraction", idx / (len(full) - 1))
                ti = min(
                    range(len(train_f)),
                    key=lambda i: abs(
                        train_f[i].get("frontier_fraction", i / (len(train_f) - 1)) - q
                    ),
                )
            w = normalize_weights(train_f[ti]["weights"], list(df_nav.columns))
            if prev_weights[idx] is not None:
                buckets[idx]["drifts"].append(
                    float((w - prev_weights[idx]).abs().sum() / 2)
                )
            prev_weights[idx] = w
            oos = float((next_ret[w.index] * w).sum())
            buckets[idx]["rets"].append(oos)
            buckets[idx]["excess"].append(oos - period_rf)

    basis = {
        "frontier_walk_forward_basis": "monthly_reestimated_frontier_fraction",
        "frontier_walk_forward_start_date": eval_dates[0] if eval_dates else None,
        "frontier_walk_forward_end_date": eval_dates[-1] if eval_dates else None,
    }
    out = []
    for b in buckets:
        if not b["rets"]:
            out.append(
                {
                    **basis,
                    "frontier_walk_forward_observations": 0,
                    "frontier_walk_forward_annualized_return": None,
                    "frontier_walk_forward_annualized_excess_return": None,
                    "frontier_walk_forward_volatility": None,
                    "frontier_walk_forward_sharpe": None,
                    "frontier_walk_forward_max_drawdown": None,
                    "frontier_walk_forward_cvar_loss": None,
                    "frontier_walk_forward_weight_stability": None,
                }
            )
            continue
        s = summarize_monthly_returns(
            b["rets"], cvar_confidence=cvar_confidence, excess_returns=b["excess"]
        )
        avg_drift = float(np.mean(b["drifts"])) if b["drifts"] else 1.0
        out.append(
            {
                **basis,
                "frontier_walk_forward_observations": s["observations"],
                "frontier_walk_forward_annualized_return": s["annualized_return"],
                "frontier_walk_forward_annualized_excess_return": s[
                    "annualized_excess_return"
                ],
                "frontier_walk_forward_volatility": s["annualized_volatility"],
                "frontier_walk_forward_sharpe": s["sharpe"],
                "frontier_walk_forward_max_drawdown": s["max_drawdown"],
                "frontier_walk_forward_cvar_loss": s["cvar_loss"],
                "frontier_walk_forward_weight_stability": float(
                    max(0.0, 1.0 - avg_drift)
                ),
            }
        )
    return out


WALK_FORWARD_METRIC_BASIS = {
    "return_series": "unit_nav_after_external_cash_flows",
    "external_cash_flow_timing": "start_of_period_unit_issuance",
    "annualized_return": "geometric_from_monthly_unit_nav_returns",
    "sharpe": "annualized_return_minus_risk_free_over_annualized_volatility",
    "max_drawdown": "unit_nav_with_initial_nav_anchor",
    "cvar_horizon": "monthly",
}


def compare_walk_forward_covariance(fixed, cand, rf: float) -> dict:
    def seg(returns, drifts):
        if len(returns) < MIN_COVARIANCE_ABLATION_SEGMENT_MONTHS:
            return {
                "status": "insufficient_data",
                "observations": len(returns),
                "minimum_observations": int(MIN_COVARIANCE_ABLATION_SEGMENT_MONTHS),
            }
        s = summarize_monthly_returns(returns)
        vol = float(s["annualized_volatility"])
        return {
            "status": "ok",
            "observations": s["observations"],
            "annualized_return": s["annualized_return"],
            "sharpe": (float(s["annualized_return"]) - rf) / vol if vol > 1e-9 else 0.0,
            "max_drawdown": s["max_drawdown"],
            "weight_stability": float(
                max(0.0, 1.0 - (float(np.mean(drifts)) if drifts else 0.0))
            ),
        }

    n = min(len(fixed.returns), len(cand.returns))
    slices = {
        "full_sample": (0, n),
        "first_half": (0, n // 2),
        "second_half": (n // 2, n),
    }
    return {
        "evaluation_scope": "complete_executable_strategy",
        "default_method": "fixed_20",
        "candidate_method": "ledoit_wolf",
        "promotion_status": "descriptive_only",
        "auto_switched": False,
        "segments": {
            name: {
                "fixed_20": seg(fixed.returns[a:b], fixed.w_drifts[a : max(a, b - 1)]),
                "ledoit_wolf": seg(cand.returns[a:b], cand.w_drifts[a : max(a, b - 1)]),
            }
            for name, (a, b) in slices.items()
        },
    }


def select_recommended_frontier_point(
    frontier_points: list[dict],
    *,
    maximum_drawdown: float,
    cvar_enabled: bool,
    maximum_cvar_loss: float,
) -> tuple[int | None, dict]:
    candidates, diagnostics = [], []
    for idx, pt in enumerate(frontier_points):
        valid = bool(
            not pt.get("solver_fallback_used") and np.isfinite(pt.get("risk", np.nan))
        )
        rej = [] if valid else ["unverified_solver"]
        pt["frontier_recommendation_eligible"] = valid
        pt["frontier_recommendation_rejection_reasons"] = rej
        rw = [
            *(
                ["max_drawdown_exceeded"]
                if (dd := pt.get("frontier_walk_forward_max_drawdown")) is not None
                and dd > maximum_drawdown
                else []
            ),
            *(
                ["cvar_exceeded"]
                if cvar_enabled
                and (cv := pt.get("frontier_walk_forward_cvar_loss")) is not None
                and cv > maximum_cvar_loss
                else []
            ),
        ]
        diagnostics.append(
            {
                "index": idx,
                "eligible": valid,
                "rejection_reasons": rej,
                "risk_warnings": rw,
            }
        )
        if valid:
            candidates.append(idx)
    selected = (
        min(candidates, key=lambda i: (frontier_points[i]["risk"], i))
        if candidates
        else (0 if frontier_points else None)
    )
    return selected, {
        "selected_index": selected,
        "fallback_used": not candidates,
        "selection_evidence": "historical_minimum_variance_reference_not_forecast",
        "requires_target_confirmation": True,
        "ranking": ["lower_theoretical_risk"],
        "eligible_count": len(candidates),
        "total_count": len(frontier_points),
        "confidence": "limited",
        "candidate_diagnostics": diagnostics,
    }
