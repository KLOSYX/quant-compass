"""Small fee-aware trade problem used by the existing monthly planner."""

import numpy as np
from scipy.optimize import linprog

from core.limits import effective_period_gross_limit


def plan_rebalance_sales(
    *,
    holdings,
    targets,
    baseline_values,
    baseline_buys,
    buy_fees,
    sell_fees,
    investment_limits,
    redemption_limits,
    available_budget,
    band,
    timestamp,
    planned_purchase_days,
    min_purchase_amount=0.0,
    amount_step=0.01,
    substitute_for=None,
    group_rebalance_trim_mode=None,
    rebalance_trim_mode="to_band",
    allow_substitute_receiving=False,
    group_band_buffer_ratio=0.5,
    exit_fund_codes=(),
):
    """First minimize absolute fee-adjusted target deviation, then turnover.

    Direction bounds prevent simultaneous buying/selling. New-money purchases
    cannot be replaced by sales. Sales must fund additional executable purchases;
    no discretionary sale to idle cash is permitted by this problem.

    When substitute_for is configured, ordinary rebalancing evaluates combined
    group exposure (primary + same-group substitutes) under a low-turnover policy:
    substitutes are retained without forced selling unless the combined group is
    overweight above the rebalance band. Proposed group trim default is "to_band"
    (trimming back into the band with buffer); "to_target" is supported for
    backtest comparison.
    """
    trim_mode = group_rebalance_trim_mode or rebalance_trim_mode
    if trim_mode not in {"to_band", "to_target"}:
        raise ValueError("invalid rebalance_trim_mode")
    diagnostics = {"band": band, "trim_mode": trim_mode, "triggered_exposures": []}
    codes = list(targets)
    capital = sum(targets.values())
    if capital <= 0:
        return {}, {**diagnostics, "status": "no_allocatable_capital"}

    sub_map = {
        str(sub): str(primary)
        for sub, primary in (substitute_for or {}).items()
        if str(sub) in targets and str(primary) in targets and str(sub) != str(primary)
    }
    subs_by_primary: dict[str, list[str]] = {}
    for sub, primary in sub_map.items():
        subs_by_primary.setdefault(primary, []).append(sub)

    groups: list[tuple[str, list[str]]] = [
        (code, [code, *sorted(subs_by_primary.get(code, ()))])
        for code in codes
        if code not in sub_map
    ]
    code_index = {code: idx for idx, code in enumerate(codes)}

    group_values = {
        owner: sum(baseline_values.get(code, 0.0) for code in members)
        for owner, members in groups
    }
    triggered = [
        owner
        for owner, value in group_values.items()
        if value > targets[owner] + band * capital + 1e-7
    ]
    diagnostics["triggered_exposures"] = triggered
    diagnostics["max_deviation_after_new_money"] = max(
        abs(value - targets[owner]) / capital for owner, value in group_values.items()
    )
    if sub_map:
        diagnostics["group_policy"] = f"low_turnover_{trim_mode}"
        if trim_mode == "to_band":
            diagnostics["group_trim_landing_ratio"] = float(group_band_buffer_ratio)
    if not triggered:
        return {}, {**diagnostics, "status": "within_band"}

    exit_set = {str(code) for code in (exit_fund_codes or ())}
    n = len(codes)
    m = len(groups)
    buy_rate = np.array([float(buy_fees.get(c, 0)) for c in codes])
    sell_rate = np.array([float(sell_fees.get(c, 0)) for c in codes])
    # b / (1+fee) is net purchased value; sell fee is withheld from gross.
    fee_vector = np.r_[buy_rate / (1 + buy_rate), sell_rate, np.zeros(m)]
    rows, rhs = [], []
    buy_bounds = [(0.0, 0.0)] * n
    sell_bounds = [(0.0, 0.0)] * n

    for g_idx, (owner, members) in enumerate(groups):
        group_target = float(targets[owner])
        group_weight = group_target / capital
        group_opening = sum(float(holdings.get(code, 0.0)) for code in members)
        group_baseline = group_values[owner]
        group_gap = group_target - group_baseline
        is_sub_group = len(members) > 1

        # Buy bounds: ordinary rebalance proceeds buy primary funds first; when
        # substitute receiving is qualified (constrained_tracking + covariance),
        # substitutes may absorb the primary's limit-blocked group gap.
        owner_i = code_index[owner]
        owner_limit = (
            0.0
            if owner in exit_set
            else effective_period_gross_limit(
                investment_limits.get(owner),
                timestamp=timestamp,
                buy_fee_rate=float(buy_rate[owner_i]),
                planned_purchase_days=planned_purchase_days,
                min_purchase_amount=min_purchase_amount,
                amount_step=amount_step,
            )
        )
        group_open_gap = max(0.0, group_target - group_opening)
        receiving_capacity = min(
            owner_limit,
            group_open_gap * (1 + buy_rate[owner_i]),
        )
        buy_bounds[owner_i] = (
            (0.0, 0.0)
            if owner in exit_set
            else (
                0.0,
                max(
                    float(baseline_buys.get(owner, 0.0)),
                    receiving_capacity if group_gap > 1e-7 else 0.0,
                ),
            )
        )
        owner_net_cap = min(group_open_gap, owner_limit / (1 + buy_rate[owner_i]))
        blocked_net_gap = max(0.0, group_open_gap - owner_net_cap)
        sub_members = members[1:]
        for sub_code in sub_members:
            sub_i = code_index[sub_code]
            if sub_code in exit_set:
                buy_bounds[sub_i] = (0.0, 0.0)
                continue
            base_sub = float(baseline_buys.get(sub_code, 0.0))
            if (
                allow_substitute_receiving
                and group_gap > 1e-7
                and blocked_net_gap > 1e-7
            ):
                sub_limit = effective_period_gross_limit(
                    investment_limits.get(sub_code),
                    timestamp=timestamp,
                    buy_fee_rate=float(buy_rate[sub_i]),
                    planned_purchase_days=planned_purchase_days,
                    min_purchase_amount=min_purchase_amount,
                    amount_step=amount_step,
                )
                sub_cap = min(sub_limit, blocked_net_gap * (1 + buy_rate[sub_i]))
                buy_bounds[sub_i] = (0.0, max(base_sub, sub_cap))
            else:
                buy_bounds[sub_i] = (0.0, base_sub)

        if (
            allow_substitute_receiving
            and sub_members
            and group_gap > 1e-7
            and blocked_net_gap > 1e-7
        ):
            sub_cap_row = np.zeros(2 * n + m)
            for sub_code in sub_members:
                sub_i = code_index[sub_code]
                sub_cap_row[sub_i] = 1.0 / (1 + buy_rate[sub_i])
            rows.append(sub_cap_row)
            rhs.append(
                max(
                    blocked_net_gap,
                    sum(
                        float(baseline_buys.get(sc, 0.0))
                        / (1 + buy_rate[code_index[sc]])
                        for sc in sub_members
                    ),
                )
            )
            group_buy_row = np.zeros(2 * n + m)
            for code in members:
                idx_m = code_index[code]
                group_buy_row[idx_m] = 1.0 / (1 + buy_rate[idx_m])
            rows.append(group_buy_row)
            rhs.append(
                max(
                    group_open_gap,
                    sum(
                        float(baseline_buys.get(c, 0.0)) / (1 + buy_rate[code_index[c]])
                        for c in members
                    ),
                )
            )

        # Sell bounds: group-level exposure decides whether selling is permitted.
        can_sell_group = owner in triggered
        buffer = (
            group_band_buffer_ratio * band * capital if trim_mode == "to_band" else 0.0
        )
        group_max_sell = max(0.0, group_baseline - group_target - buffer)

        for code in members:
            i = code_index[code]
            if can_sell_group and float(baseline_buys.get(code, 0.0)) <= 1e-7:
                individual_max = min(
                    float(holdings.get(code, 0.0)),
                    float(redemption_limits.get(code, holdings.get(code, 0.0))),
                )
                individual_max = min(individual_max, group_max_sell)
                sell_bounds[i] = (0.0, max(0.0, individual_max))
            else:
                sell_bounds[i] = (0.0, 0.0)

        if is_sub_group and can_sell_group:
            cap_row = np.zeros(2 * n + m)
            for code in members:
                cap_row[n + code_index[code]] = 1.0
            rows.append(cap_row)
            rhs.append(group_max_sell)

        delta = group_weight * fee_vector
        for code in members:
            i = code_index[code]
            delta[i] += 1 / (1 + buy_rate[i])
            delta[n + i] -= 1
        for sign in (1, -1):
            row = sign * delta.copy()
            row[2 * n + g_idx] = -1
            rows.append(row)
            rhs.append(sign * (group_target - group_opening))

    funding = np.r_[np.ones(n), -(1 - sell_rate), np.zeros(m)]
    rows.extend([funding, -funding])
    rhs.extend([available_budget, -sum(baseline_buys.values())])
    bounds = buy_bounds + sell_bounds + [(0, None)] * m
    objective = np.r_[np.zeros(2 * n), np.ones(m)]
    try:
        first = linprog(objective, A_ub=rows, b_ub=rhs, bounds=bounds, method="highs")
        if not first.success:
            return {}, {
                **diagnostics,
                "status": "solver_fallback",
                "solver_message": first.message,
            }
        # Keep the best tracking error to sub-cent precision, then prefer fewer sales.
        second = linprog(
            np.r_[np.zeros(n), np.ones(n), np.zeros(m)],
            A_ub=[*rows, objective],
            b_ub=[*rhs, first.fun + 1e-6],
            bounds=bounds,
            method="highs",
        )
        if second.success:
            # A third LP expresses a true priority, not an arbitrary mixed weight.
            third = linprog(
                np.r_[np.ones(n), np.zeros(n + m)],
                A_ub=[*rows, objective, np.r_[np.zeros(n), np.ones(n), np.zeros(m)]],
                b_ub=[*rhs, first.fun + 1e-6, second.fun + 1e-6],
                bounds=bounds,
                method="highs",
            )
            if third.success:
                second = third
    except (ValueError, RuntimeError) as exc:
        return {}, {
            **diagnostics,
            "status": "solver_fallback",
            "solver_message": str(exc),
        }
    answer = second if second.success else first
    if np.max(np.asarray(rows) @ answer.x - rhs) > 1e-5:
        return {}, {**diagnostics, "status": "solver_residual_failed"}
    sales = {
        c: float(np.floor((answer.x[n + i] + 1e-6) * 100) / 100)
        for i, c in enumerate(codes)
        if answer.x[n + i] >= 0.01
    }
    return sales, {
        **diagnostics,
        "status": "rebalance_planned"
        if sales
        else "purchase_capacity_or_redemption_limited",
        "continuous_tracking_error": float(first.fun),
        "solver": "highs-linear-tracking-then-turnover",
    }


def classify_rebalance_status(status):
    if status in {"disabled", "within_band"}:
        return "policy_hold"
    if status in {
        "awaiting_existing_orders",
        "cash_repair_or_exit_first",
        "no_allocatable_capital",
    }:
        return "deferred_by_priority"
    if status == "rebalance_planned":
        return status
    if status in {
        "purchase_capacity_or_redemption_limited",
        "rounded_purchase_capacity_insufficient",
        "rounded_sale_search_limit_reached",
        "no_post_fee_tracking_improvement",
        "solver_fallback",
        "solver_residual_failed",
    }:
        return "planner_unexecutable"
    raise ValueError(f"unknown rebalance status: {status}")
