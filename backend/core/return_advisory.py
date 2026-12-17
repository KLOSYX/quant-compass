"""Descriptive rolling comparison, never an order or an expected return."""

import numpy as np
from core.monthly_cash import minimum_sale, net_sale, net_buy, floor_cash, money
from core.rebalancing import volatility, EPS, RF
from core.execution import execute_monthly_plan


def gain_stats(d):
    mean = float(np.mean(d))
    v = d - mean
    omega = float(v @ v)
    for lag in range(1, 12):
        omega += 2 * (1 - lag / 12) * float(v[lag:] @ v[:-lag])
    return mean, mean - 1.96 * np.sqrt(max(0.0, omega)) / len(v)


def receiving_inputs(plan, kwargs, excluded):
    limits = {}
    for c, f in {**plan.funds, RF: None}.items():
        if kwargs["substitute_for"].get(c, c) in excluded:
            limits[c] = {"monthly_limit": 0.0}
            continue
        config = kwargs["investment_limits"].get(c)
        if config is not None:
            row = config.model_dump() if hasattr(config, "model_dump") else dict(config)
            row["prior_gross_buy"] = row.get("prior_gross_buy", 0) + (
                f.gross_buy if f else plan.risk_free_gross_buy
            )
            limits[c] = row
    return dict(
        kwargs,
        current_holdings={c: f.executable_holding for c, f in plan.funds.items()},
        current_risk_free=plan.risk_free_after,
        current_cash=0.0,
        minimum_cash_reserve=0.0,
        target_cash=0.0,
        available_existing_cash=0.0,
        investment_limits=limits,
        repair_cash_reserve=False,
        allocation_method="proportional_gap",
        execution_covariance=None,
    )


def baskets(code, upper, fee, base):
    # Lock the legal purchase basket before solving for the minimum funding sale.
    seen = set()
    for step in range(100, 0, -1):
        gross = floor_cash(upper * step / 100 + 1e-9)
        budget = net_sale(gross, fee)
        if not budget:
            continue
        trial = execute_monthly_plan(**dict(base, monthly_budget=budget))
        buys = {c: f.gross_buy for c, f in trial.funds.items() if f.gross_buy}
        if trial.risk_free_gross_buy:
            buys[RF] = trial.risk_free_gross_buy
        key = tuple(sorted(buys.items()))
        if not key or key in seen:
            continue
        seen.add(key)
        total = money(sum(buys.values()))
        if total > budget:
            continue
        sale = minimum_sale(total, gross, fee)
        if sale <= upper and net_sale(sale, fee) >= total:
            yield sale, buys, total


def evaluate_adjustment(plan, ctx, kwargs, k, h, cov, assets, target, caps, sold):
    if RF in h and ctx.risk_free_rate is None:
        return {"status": "missing_rate"}
    codes = list(h)
    current = assets / k
    means = h.mean().values * 12
    goal = float(target @ means)
    actual = float(current @ means)
    config = float(current.sum() * goal - actual)
    result = dict(
        status="no_evidence",
        historical_gap=goal - actual,
        configuration_gap=config,
        target_annual_mean=goal,
        projected_annual_mean=actual,
        cash_gap=(k - sum(assets) - plan.pending_sale_proceeds - plan.transaction_fees)
        * goal
        / k,
        pending_gap=plan.pending_sale_proceeds * goal / k,
        fee_gap=plan.transaction_fees * goal / k,
    )
    if len(h) < 35:
        return dict(result, status="insufficient_history")
    if config <= EPS or not caps:
        return result
    limit = max(volatility(current, cov), volatility(target, cov)) + EPS
    windows = np.lib.stride_tricks.sliding_window_view(1 + h.values, 12, axis=0)
    full = windows.prod(axis=2)
    delayed = windows[:, :, 1:].prod(axis=2)
    owners = kwargs["substitute_for"]
    best = None
    for i, c in enumerate(codes):
        group = owners.get(c, c)
        if group not in caps:
            continue
        upper = floor_cash(
            min(caps[group], assets[i], ctx.redemption_limits.get(c, assets[i]))
        )
        fee = ctx.sell_fees.get(c, 0.0)
        base = receiving_inputs(plan, kwargs, sold | {group})
        for s, buys, b in baskets(c, upper, fee, base):
            if not set(buys).issubset(codes):
                continue
            pending = current.copy()
            pending[i] -= s / k
            added = np.array(
                [net_buy(buys.get(j, 0.0), ctx.buy_fees.get(j, 0.0)) for j in codes]
            )
            v1 = volatility(pending, cov)
            v2 = volatility(pending + added / k, cov)
            if max(v1, v2) > limit:
                continue
            # All identical assets cancel. Hold the incremental buys for 11 months.
            diffs = delayed @ added - s * full[:, i] + (net_sale(s, fee) - b)
            mean, lower = gain_stats(diffs)
            rank = (-lower, -mean, s + b, c)
            if lower <= 0 or (best is not None and rank >= best):
                continue
            best = rank
            result.update(
                status="research_only",
                code=c,
                gross_sell=s,
                simulated_buys=buys,
                simulated_fees=money(s - net_sale(s, fee) + b - sum(added)),
                mean_gain=money(mean),
                lower_bound=money(lower),
                windows=len(diffs),
                pending_volatility=v1,
                reallocated_volatility=v2,
            )
    return result
