"""Constrained-tracking and proportional-gap buy allocator with limit re-exports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Literal

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from core.domain import finite_number, non_negative_number, validate_finite_mapping
from core.frontier import CovarianceMethod, estimate_covariance
from core.limits import (
    _ceil_to_step,
    _norm_limit,
    decompose_legal_daily_orders,
    effective_period_gross_limit,
    executable_single_order,
    get_monthly_investment_limits,
    max_executable_period_buy,
    monthly_investment_limit,
)

__all__ = [
    "ALLOCATION_METHODS",
    "AllocationMethod",
    "BuyAllocationDiagnostics",
    "BuyAllocationResult",
    "OPTIMIZER_EPSILON",
    "_ceil_to_step",
    "allocate_buy_amounts",
    "build_execution_covariance",
    "decompose_legal_daily_orders",
    "effective_period_gross_limit",
    "executable_single_order",
    "get_monthly_investment_limits",
    "max_executable_period_buy",
    "monthly_investment_limit",
    "normalize_substitute_for",
    "strategic_fund_codes",
    "validate_execution_metadata",
]

AllocationMethod = Literal["proportional_gap", "constrained_tracking"]
ALLOCATION_METHODS = frozenset({"proportional_gap", "constrained_tracking"})
OPTIMIZER_EPSILON = 1e-9


@dataclass(frozen=True)
class BuyAllocationDiagnostics:
    method: str
    status: str
    fallback_used: bool
    message: str | None
    tracking_error_before: float | None
    tracking_error_after: float | None
    binding_limits: tuple[str, ...]
    substitute_purchases: Mapping[str, float]
    eligible_substitutes: tuple[str, ...]
    unspent_budget: float
    unspent_reason: str | None
    unspent_reasons: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class BuyAllocationResult:
    gross_allocations: Mapping[str, float]
    diagnostics: BuyAllocationDiagnostics


def normalize_substitute_for(
    fund_codes: Sequence[str], substitute_for: Mapping[str, str] | None
) -> dict[str, str]:
    code_set = set(dict.fromkeys(fund_codes))
    supplied = {
        str(s).strip(): str(p).strip()
        for s, p in (substitute_for or {}).items()
        if str(p or "").strip()
    }
    for bad, msg in (
        (
            sorted(set(supplied) - code_set),
            "substitute_for contains substitutes outside the current analysis universe: ",
        ),
        (
            sorted(set(supplied.values()) - code_set),
            "substitute_for references primary funds outside the current analysis universe: ",
        ),
        (
            sorted(s for s, p in supplied.items() if s == p),
            "a substitute fund cannot reference itself as primary: ",
        ),
        (
            sorted(set(supplied.values()) & set(supplied)),
            "substitute relationships must reference strategic primary funds, not other substitutes: ",
        ),
    ):
        if bad:
            raise ValueError(msg + ", ".join(bad))
    return supplied


def validate_execution_metadata(
    *,
    fund_codes: Sequence[str],
    target_weights: Mapping[str, float],
    substitute_for: Mapping[str, str] | None,
    allocation_method: str,
) -> dict[str, str]:
    if allocation_method not in ALLOCATION_METHODS:
        raise ValueError(
            f"execution_allocation_method must be one of {sorted(ALLOCATION_METHODS)}"
        )
    rels = normalize_substitute_for(fund_codes, substitute_for)
    if bad := sorted(
        c for c in rels if float(target_weights.get(c, 0.0) or 0.0) > 1e-12
    ):
        raise ValueError(
            "substitute funds must have zero strategic target weight: " + ", ".join(bad)
        )
    return rels


def strategic_fund_codes(
    fund_codes: Sequence[str], substitute_for: Mapping[str, str] | None
) -> list[str]:
    rels = normalize_substitute_for(fund_codes, substitute_for)
    return [c for c in fund_codes if c not in rels]


def build_execution_covariance(
    nav_history: pd.DataFrame,
    fund_codes: Sequence[str],
    *,
    estimation_window: int,
    covariance_method: CovarianceMethod = "fixed_20",
) -> pd.DataFrame | None:
    codes = list(dict.fromkeys(fund_codes))
    if not codes or any(c not in nav_history.columns for c in codes):
        return None
    returns = (
        nav_history[codes]
        .astype(float)
        .pct_change()
        .replace([np.inf, -np.inf], np.nan)
        .dropna(how="any")
        .tail(estimation_window)
    )
    if len(returns) < 3:
        return None
    return (
        estimate_covariance(returns, covariance_method)[0]
        .reindex(index=codes, columns=codes)
        .fillna(0.0)
    )


def _water_fill(
    codes, net_gaps, net_caps, fees, max_gross, agg_net_cap
) -> dict[str, float]:
    alloc, net_alloc = dict.fromkeys(codes, 0.0), dict.fromkeys(codes, 0.0)
    rem_cash, rem_agg = max(0.0, float(max_gross)), max(0.0, float(agg_net_cap))
    active = {
        c
        for c in codes
        if net_gaps.get(c, 0.0) > OPTIMIZER_EPSILON
        and net_caps.get(c, 0.0) > OPTIMIZER_EPSILON
    }
    while active and rem_cash > OPTIMIZER_EPSILON and rem_agg > OPTIMIZER_EPSILON:
        demands = {
            c: min(
                max(0.0, net_gaps[c] - net_alloc[c]),
                max(0.0, net_caps[c] - net_alloc[c]),
            )
            for c in active
        }
        active = {c for c in active if demands[c] > OPTIMIZER_EPSILON}
        if not active:
            break
        w_gaps = {c: max(0.0, net_gaps[c] - net_alloc[c]) for c in active}
        total_w = sum(w_gaps.values())
        desired = {c: min(total_w, rem_agg) * w_gaps[c] / total_w for c in active}
        desired_gross = sum(desired[c] * (1.0 + fees[c]) for c in active)
        scale = min(1.0, rem_cash / desired_gross) if desired_gross > 0 else 0.0
        spent = added = 0.0
        for c in sorted(active):
            if (add_net := min(demands[c], desired[c] * scale)) <= OPTIMIZER_EPSILON:
                continue
            add_gross = add_net * (1.0 + fees[c])
            alloc[c] += add_gross
            net_alloc[c] += add_net
            spent += add_gross
            added += add_net
            if demands[c] - add_net <= OPTIMIZER_EPSILON:
                active.discard(c)
        rem_cash, rem_agg = max(0.0, rem_cash - spent), max(0.0, rem_agg - added)
        if spent <= OPTIMIZER_EPSILON:
            break
    return alloc


def _check_feasible(
    alloc_in,
    fees,
    upper,
    gross_limits,
    group_members,
    group_caps,
    max_cash,
    agg_gap,
    tol=1e-6,
) -> dict[str, float] | None:
    alloc = {c: finite_number(alloc_in.get(c, 0.0), f"allocation {c}") for c in upper}
    res = {
        "non_negative": max((max(0.0, -v) for v in alloc.values()), default=0.0),
        "gross_budget": max(0.0, sum(alloc.values()) - max_cash),
        "aggregate_net_gap": max(
            0.0, sum(alloc[c] / (1.0 + fees[c]) for c in alloc) - agg_gap
        ),
        "per_fund_upper": max(
            (max(0.0, alloc[c] - upper[c]) for c in alloc), default=0.0
        ),
        "monthly_limit": max(
            (max(0.0, alloc[c] - gross_limits[c]) for c in alloc), default=0.0
        ),
        "substitution_group": max(
            (
                max(
                    0.0,
                    sum(alloc[c] / (1.0 + fees[c]) for c in members)
                    - group_caps.get(p, 0.0),
                )
                for p, members in group_members.items()
            ),
            default=0.0,
        ),
    }
    return None if all(v <= tol for v in res.values()) else res


def allocate_buy_amounts(
    *,
    fund_codes: Sequence[str],
    post_sell_holdings: Mapping[str, float],
    target_holdings: Mapping[str, float],
    target_weights: Mapping[str, float],
    buy_fees: Mapping[str, float] | None,
    max_cash_to_spend: float,
    investment_limits: Mapping[str, object] | None,
    timestamp=None,
    allocation_method: AllocationMethod = "proportional_gap",
    covariance: pd.DataFrame | None = None,
    substitute_for: Mapping[str, str] | None = None,
    planned_purchase_days: int | None = None,
    independent_gaps: bool = False,
) -> BuyAllocationResult:
    codes = list(dict.fromkeys(fund_codes))
    rels = validate_execution_metadata(
        fund_codes=codes,
        target_weights=target_weights,
        substitute_for=substitute_for,
        allocation_method=allocation_method,
    )
    current = validate_finite_mapping(
        {c: post_sell_holdings.get(c, 0.0) for c in codes},
        "post-sell holding",
        non_negative=True,
    )
    targets = validate_finite_mapping(
        {c: target_holdings.get(c, 0.0) for c in codes},
        "target holding",
        non_negative=True,
    )
    weights = validate_finite_mapping(
        {c: target_weights.get(c, 0.0) for c in codes},
        "target weight",
        non_negative=True,
    )
    fees = validate_finite_mapping(
        {c: (buy_fees or {}).get(c, 0.0) for c in codes}, "buy fee", non_negative=True
    )
    for c, f in fees.items():
        if f >= 1.0:
            raise ValueError(f"buy fee {c} must be less than 1")
    max_cash = non_negative_number(max_cash_to_spend, "max_cash_to_spend")

    nominal = get_monthly_investment_limits(
        codes, investment_limits, timestamp, planned_purchase_days=planned_purchase_days
    )
    gross_limits = {}
    for c in codes:
        basis = (_norm_limit((investment_limits or {}).get(c)) or {}).get(
            "limit_basis", "gross_cash_out"
        )
        if basis not in {"gross_cash_out", "net_asset_add"}:
            raise ValueError(
                f"investment limit basis for {c} must be gross_cash_out or net_asset_add"
            )
        val = float(nominal.get(c, np.inf))
        if np.isnan(val) or val < 0:
            raise ValueError(f"limit {c} must be a non-negative number")
        gross_limits[c] = val * (1.0 + fees[c]) if basis == "net_asset_add" else val

    strategic = [c for c in codes if c not in rels]
    subs_by_p: dict[str, list[str]] = {}
    for s, p in rels.items():
        subs_by_p.setdefault(p, []).append(s)
    p_gaps = {
        c: (
            max(
                0.0,
                targets[c]
                - (current[c] + sum(current[s] for s in subs_by_p.get(c, ()))),
            )
            if weights[c] > OPTIMIZER_EPSILON
            else 0.0
        )
        for c in strategic
    }
    agg_gap = (
        sum(p_gaps.values())
        if independent_gaps
        else max(0.0, sum(targets.values()) - sum(current.values()))
    )
    safe_p = _water_fill(
        strategic,
        p_gaps,
        {c: min(p_gaps[c], gross_limits[c] / (1.0 + fees[c])) for c in strategic},
        fees,
        max_cash,
        agg_gap,
    )
    safe = {c: safe_p.get(c, 0.0) for c in codes}
    group_members = {p: tuple(sorted(subs)) for p, subs in sorted(subs_by_p.items())}
    group_caps = {
        p: min(
            max(
                0.0,
                p_gaps.get(p, 0.0)
                - min(p_gaps.get(p, 0.0), gross_limits[p] / (1.0 + fees[p])),
            ),
            agg_gap,
        )
        for p in group_members
    }
    upper = {
        c: min(gross_limits[c], p_gaps[c] * (1.0 + fees[c]), max_cash)
        if c in p_gaps
        else 0.0
        for c in codes
    }
    for p, subs in group_members.items():
        for s in subs:
            upper[s] = min(gross_limits[s], group_caps[p] * (1.0 + fees[s]), max_cash)
    if bad := _check_feasible(
        safe, fees, upper, gross_limits, group_members, group_caps, max_cash, agg_gap
    ):
        raise RuntimeError(
            f"safe execution envelope produced an infeasible baseline: {bad}"
        )
    net_gaps = {c: max(0.0, targets[c] - current[c]) for c in codes}

    def build_result(
        alloc, status, fallback_used, message, te_b=None, te_a=None, opt_ok=False
    ) -> BuyAllocationResult:
        unspent = max(0.0, max_cash - sum(alloc.values()))
        unspent_reason = (
            None
            if unspent <= OPTIMIZER_EPSILON
            else "optimizer_preferred_cash"
            if opt_ok
            else "aggregate_target_reached"
            if agg_gap <= OPTIMIZER_EPSILON
            else "investment_limits_blocked"
            if any(
                np.isfinite(lim) and alloc.get(c, 0.0) + OPTIMIZER_EPSILON >= lim
                for c, lim in gross_limits.items()
            )
            else "no_positive_target_capacity"
        )
        unspent_reasons = {}
        if not opt_ok:
            for c, gap in net_gaps.items():
                if (
                    gap <= OPTIMIZER_EPSILON
                    or alloc.get(c, 0.0) / (1.0 + fees[c]) + OPTIMIZER_EPSILON >= gap
                ):
                    continue
                lim = gross_limits[c]
                unspent_reasons[c] = (
                    "monthly_limit_zero"
                    if lim <= OPTIMIZER_EPSILON
                    else "monthly_limit_reached"
                    if np.isfinite(lim) and alloc.get(c, 0.0) + OPTIMIZER_EPSILON >= lim
                    else "monthly_budget_exhausted"
                    if unspent <= OPTIMIZER_EPSILON
                    else "allocation_fallback"
                )
        return BuyAllocationResult(
            gross_allocations=alloc,
            diagnostics=BuyAllocationDiagnostics(
                method=allocation_method,
                status=status,
                fallback_used=fallback_used,
                message=message,
                tracking_error_before=te_b,
                tracking_error_after=te_a,
                binding_limits=tuple(
                    c
                    for c, lim in gross_limits.items()
                    if np.isfinite(lim)
                    and alloc.get(c, 0.0) > OPTIMIZER_EPSILON
                    and abs(alloc[c] - lim) <= 1e-6
                ),
                substitute_purchases={
                    c: alloc[c] for c in rels if alloc.get(c, 0.0) > OPTIMIZER_EPSILON
                },
                eligible_substitutes=tuple(sorted(rels)),
                unspent_budget=unspent,
                unspent_reason=unspent_reason,
                unspent_reasons=unspent_reasons,
            ),
        )

    def fallback(status: str, message: str | None) -> BuyAllocationResult:
        return build_result(
            dict(safe), status, allocation_method != "proportional_gap", message
        )

    if allocation_method == "proportional_gap":
        return fallback("ok", None)
    if covariance is None:
        return fallback(
            "fallback_missing_covariance",
            "insufficient overlapping history for constrained tracking",
        )
    missing = [
        c for c in codes if c not in covariance.index or c not in covariance.columns
    ]
    present = [c for c in codes if c not in set(missing)]
    present_cov = (
        covariance.reindex(index=present, columns=present)
        if present
        else pd.DataFrame()
    )
    if (
        (
            missing
            and not all(
                current[c] <= OPTIMIZER_EPSILON
                and targets[c] <= OPTIMIZER_EPSILON
                and upper[c] <= OPTIMIZER_EPSILON
                for c in missing
            )
        )
        or not present
        or present_cov.isna().any().any()
        or not np.isfinite(present_cov.to_numpy()).all()
    ):
        return fallback(
            "fallback_invalid_covariance",
            "execution covariance does not cover the complete execution universe",
        )
    cov_df = covariance.reindex(index=codes, columns=codes).fillna(0.0)

    cur_v, tgt_v = (
        np.array([current[c] for c in codes]),
        np.array([targets[c] for c in codes]),
    )
    inv_fees = 1.0 / np.array([1.0 + fees[c] for c in codes])
    cov_v = cov_df.to_numpy(dtype=float)
    evals, evecs = np.linalg.eigh((cov_v + cov_v.T) / 2.0)
    cov_v = evecs @ np.diag(np.maximum(evals, 0.0)) @ evecs.T
    opt_cov = cov_v / max(float(np.max(np.diag(cov_v))), 1e-12)
    scale = max(float(tgt_v.sum()), float(cur_v.sum()), 1.0)
    base_dev, ones = (cur_v - tgt_v) / scale, np.ones(len(codes), dtype=float)
    initial = np.array([safe[c] for c in codes], dtype=float)
    constraints = [
        {
            "type": "ineq",
            "fun": lambda b: float(max_cash / scale - np.sum(b)),
            "jac": lambda _: -ones,
        },
        {
            "type": "ineq",
            "fun": lambda b: float(agg_gap / scale - float(b @ inv_fees)),
            "jac": lambda _: -inv_fees,
        },
    ]
    if float(np.sum(initial)) > OPTIMIZER_EPSILON:
        safe_s = float(np.sum(initial)) / scale
        constraints.append(
            {
                "type": "ineq",
                "fun": lambda b: float(np.sum(b) - safe_s),
                "jac": lambda _: ones,
            }
        )
    for prim, members in group_members.items():
        gw = np.zeros(len(codes), dtype=float)
        for c in members:
            gw[codes.index(c)] += inv_fees[codes.index(c)]
        cap_s = group_caps.get(prim, 0.0) / scale
        constraints.append(
            {
                "type": "ineq",
                "fun": lambda b, w=gw, cap=cap_s: float(cap - float(b @ w)),
                "jac": lambda _, w=gw: -w,
            }
        )

    res = minimize(
        lambda b: float((d := base_dev + b * inv_fees) @ opt_cov @ d),
        initial / scale,
        jac=lambda b: 2.0 * (opt_cov @ (base_dev + b * inv_fees)) * inv_fees,
        method="SLSQP",
        bounds=[(0.0, upper[c] / scale) for c in codes],
        constraints=constraints,
        options={"ftol": 1e-14, "maxiter": 500},
    )
    if not res.success or not np.all(np.isfinite(res.x)):
        return fallback("fallback_solver_failure", str(res.message))
    gross_sol = res.x * scale
    optimized = {c: max(0.0, float(gross_sol[i])) for i, c in enumerate(codes)}
    if bad := _check_feasible(
        optimized,
        fees,
        upper,
        gross_limits,
        group_members,
        group_caps,
        max_cash,
        agg_gap,
    ):
        return fallback("fallback_constraint_residual", str(bad))

    def te(h):
        d = (h - tgt_v) / scale
        return float(np.sqrt(max(float(d @ cov_v @ d), 0.0)))

    return build_result(
        optimized,
        "ok",
        False,
        None,
        te(cur_v),
        te(cur_v + gross_sol * inv_fees),
        opt_ok=True,
    )
