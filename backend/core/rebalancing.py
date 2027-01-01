"""S1 v3.4 volatility-gated sales and descriptive rolling 12-month return-adjustment advisory."""

from __future__ import annotations

from dataclasses import replace
from math import sqrt

import numpy as np
import pandas as pd

from core.domain import asset_return_verified
from core.execution import (
    execute_monthly_plan,
    floor_cash,
    minimum_sale,
    money,
    net_buy,
    net_sale,
)
from core.frontier import estimate_covariance

EPS = 1e-12
RF = "RiskFree"
POLICY_VERSION = "s1-3.4"


def month_index(index):
    return pd.DatetimeIndex(index).tz_localize(None).to_period("M")


def completed_returns(nav, as_of):
    if nav.empty:
        return pd.DataFrame()
    monthly = nav.sort_index()
    monthly = monthly.groupby(month_index(monthly.index)).last()
    cutoff = pd.Timestamp(as_of).tz_localize(None).to_period("M")
    monthly = monthly.loc[monthly.index < cutoff]
    if monthly.empty:
        return pd.DataFrame()
    return (
        monthly.reindex(pd.period_range(monthly.index.min(), cutoff - 1, freq="M"))
        .pct_change(fill_method=None)
        .iloc[1:]
    )


def snapshot_returns(snapshot, as_of):
    nav = pd.DataFrame(
        {
            k: v.values
            for k, v in snapshot.total_return_series.items()
            if k != RF and asset_return_verified(snapshot.return_quality, k)
        }
    )
    return completed_returns(nav, as_of)


def window(history, codes, ctx, as_of):
    if history is None or history.empty:
        return pd.DataFrame()
    h = history.copy()
    if not isinstance(h.index, pd.PeriodIndex):
        h.index = month_index(h.index)
    end = pd.Timestamp(as_of).tz_localize(None).to_period("M") - 1
    dates = pd.period_range(
        end=end, periods=min(ctx.estimation_window, len(h)), freq="M"
    )
    if RF in codes:
        h[RF] = (1 + (ctx.risk_free_rate or 0)) ** (1 / 12) - 1
    mat = h.reindex(index=dates, columns=codes)
    bad = np.flatnonzero(
        ~np.isfinite(mat.values).all(axis=1) | (mat.values < -1).any(axis=1)
    )
    return mat.iloc[bad[-1] + 1 :] if len(bad) else mat


def volatility(x, cov):
    return sqrt(max(0.0, float(x @ cov @ x)))


def capacities(values, targets, owners, bought, ctx, k):
    groups: dict[str, float] = {}
    for code, v in values.items():
        g = owners.get(code, code)
        groups[g] = groups.get(g, 0.0) + v
    band = k * ctx.rebalance_band
    trim = band / 2 if ctx.rebalance_trim_mode == "to_band" else 0.0
    return {
        g: floor_cash(v - targets[g] - trim + 1e-9)
        for g, v in groups.items()
        if g not in bought and v > targets[g] + band + 1e-8
    }


def choose_sales(codes, assets, cov, k, target_vol, owners, limits, ctx):
    remaining, x, orders = dict(limits), assets.copy() / k, {}
    while (before := volatility(x, cov)) > target_vol + EPS:
        choices = []
        for i, code in enumerate(codes):
            owner = owners.get(code, code)
            if code in orders or cov[i, i] <= 0:
                continue
            cents = int(
                round(
                    floor_cash(
                        min(
                            remaining.get(owner, 0),
                            assets[i],
                            ctx.redemption_limits.get(code, assets[i]),
                        )
                    )
                    * 100
                )
            )
            if cents <= 0:
                continue
            a, b = cov[i, i], float(cov[i] @ x)
            if b <= 0:
                continue
            pts = {0, cents}
            disc = b * b - a * (before**2 - target_vol**2)
            for t in (b / a, (b - sqrt(max(0.0, disc))) / a):
                j = int(t * k * 100)
                pts.update((j, j + 1))
            for j in pts:
                if not 0 < j <= cents:
                    continue
                s = j / 100
                trial = x.copy()
                trial[i] -= s / k
                after = volatility(trial, cov)
                if after >= before - EPS:
                    continue
                fee = money(s - net_sale(s, ctx.sell_fees.get(code, 0)))
                rank = (
                    (0, s, fee, code)
                    if after <= target_vol + EPS
                    else (1, after, fee, code, s)
                )
                choices.append((rank, i, s))
        if not choices:
            break
        _, i, s = min(choices)
        code = codes[i]
        owner = owners.get(code, code)
        remaining[owner] = money(remaining[owner] - s)
        orders[code] = s
        x[i] -= s / k
    changed = True
    while changed:
        changed = False
        for code in reversed(list(orders)):
            i = codes.index(code)
            trial = x.copy()
            trial[i] += orders[code] / k
            if volatility(trial, cov) <= max(target_vol, volatility(x, cov)) + EPS:
                x = trial
                del orders[code]
                changed = True
    return orders


def post_sales(plan, orders, ctx):
    funds = dict(plan.funds)
    proceeds = 0.0
    for code, s in orders.items():
        f = funds[code]
        net = net_sale(s, ctx.sell_fees.get(code, 0))
        funds[code] = replace(
            f,
            gross_sell=s,
            net_sell_proceeds=net,
            executable_holding=f.executable_holding - s,
            allocation_state="REBALANCE",
        )
        proceeds += net
    gross = money(sum(orders.values()))
    return replace(
        plan,
        funds=funds,
        total_gross_sell=gross,
        total_net_sell_proceeds=money(proceeds),
        pending_sale_proceeds=money(proceeds),
        transaction_fees=money(plan.transaction_fees + gross - proceeds),
    )


def gate(plan, ctx, k):
    if not ctx.rebalance_enabled:
        return "disabled"
    if ctx.pending_sale_proceeds or any(ctx.pending_sell_amounts.values()):
        return "awaiting_existing_orders"
    if ctx.exit_fund_codes or plan.total_gross_sell or plan.cash_reserve_shortfall:
        return "cash_repair_or_exit_first"
    if not ctx.carry_confirmed:
        return "carry_unconfirmed"
    return None if k else "no_allocatable_capital"


def sale_row(code, s, net, reason):
    return dict(
        code=code, gross_sell=s, net_pending=net, fee=money(s - net), reason=reason
    )


def gain_stats(d):
    mean = float(np.mean(d))
    v = d - mean
    omega = float(v @ v) + sum(
        2 * (1 - lag / 12) * float(v[lag:] @ v[:-lag]) for lag in range(1, 12)
    )
    return mean, mean - 1.96 * np.sqrt(max(0.0, omega)) / len(v)


def receiving_inputs(plan, kwargs, excluded):
    limits = {}
    for c, f in {**plan.funds, RF: None}.items():
        if kwargs["substitute_for"].get(c, c) in excluded:
            limits[c] = {"monthly_limit": 0.0}
        elif (cfg := kwargs["investment_limits"].get(c)) is not None:
            row = cfg.model_dump() if hasattr(cfg, "model_dump") else dict(cfg)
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
    seen = set()
    for step in range(100, 0, -1):
        gross = floor_cash(upper * step / 100 + 1e-9)
        if not (budget := net_sale(gross, fee)):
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
        if total <= budget:
            sale = minimum_sale(total, gross, fee)
            if sale <= upper and net_sale(sale, fee) >= total:
                yield sale, buys, total


def evaluate_adjustment(plan, ctx, kwargs, k, h, cov, assets, target, caps, sold):
    if RF in h and ctx.risk_free_rate is None:
        return {"status": "missing_rate"}
    codes = list(h)
    current = assets / k
    means = h.mean().values * 12
    goal, actual = float(target @ means), float(current @ means)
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
    full, delayed = windows.prod(axis=2), windows[:, :, 1:].prod(axis=2)
    owners, best = kwargs["substitute_for"], None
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
            v1, v2 = volatility(pending, cov), volatility(pending + added / k, cov)
            if max(v1, v2) > limit:
                continue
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


def review_exposure(plan, ctx, history, kwargs, k, risk, advisory):
    values = {c: f.executable_holding for c, f in plan.funds.items()}
    targets = {c: f.target_holding for c, f in plan.funds.items()}
    values[RF], targets[RF] = plan.risk_free_after, plan.target_risk_free
    owners = kwargs["substitute_for"]
    bought = {owners.get(c, c) for c, f in plan.funds.items() if f.gross_buy} | (
        {RF} if plan.risk_free_gross_buy else set()
    )
    caps = capacities(values, targets, owners, bought, ctx, k)
    groups: dict[str, float] = {}
    for c, v in values.items():
        g = owners.get(c, c)
        groups[g] = groups.get(g, 0.0) + v
    risk.update(
        triggered_exposures=list(caps),
        max_deviation_after_new_money=max(
            abs(v - targets[g]) for g, v in groups.items()
        )
        / k,
        group_policy=f"low_turnover_{ctx.rebalance_trim_mode}",
        group_trim_landing_ratio=0.5 if ctx.rebalance_trim_mode == "to_band" else 0.0,
    )
    codes = sorted(c for c in values if values[c] or targets[c])
    h = window(history, codes, ctx, kwargs["timestamp"])
    risk["observations"] = len(h)
    if len(h) < 24 or not codes:
        return plan, "insufficient_history", {"status": "insufficient_history"}
    risk.update(window_start=str(h.index[0]), window_end=str(h.index[-1]))
    cov = estimate_covariance(h)[0].values * 12
    assets = np.array([values[c] for c in codes], dtype=float)
    target = np.array([targets[c] / k for c in codes])
    threshold, before = volatility(target, cov), volatility(assets / k, cov)
    orders = choose_sales(codes, assets, cov, k, threshold, owners, caps, ctx)
    if orders:
        plan = post_sales(plan, orders, ctx)
        assets -= np.array([orders.get(c, 0.0) for c in codes])
    after = volatility(assets / k, cov)
    risk.update(
        volatility_before=before,
        volatility_after=after,
        target_volatility=threshold,
        target_reached=after <= threshold + EPS,
    )
    status = (
        "rebalance_planned"
        if orders
        else ("within_band" if not caps else "no_risk_sale")
    )
    sold = {owners.get(c, c) for c in orders}
    info = {"status": "simulation_only"}
    if advisory:
        try:
            info = evaluate_adjustment(
                plan,
                ctx,
                kwargs,
                k,
                h,
                cov,
                assets,
                target,
                {g: s for g, s in caps.items() if g not in sold},
                sold,
            )
        except (RuntimeError, ArithmeticError, ValueError, np.linalg.LinAlgError):
            info = {"status": "solver_fallback"}
    return plan, status, info


def review_month(plan, ctx, history, kwargs, capital, *, advisory=True):
    k = capital.base
    hold = gate(plan, ctx, k)
    risk = {
        "band": ctx.rebalance_band,
        "trim_mode": ctx.rebalance_trim_mode,
        "triggered_exposures": [],
        "conditional_buys_after_settlement": {},
    }
    info = {"status": hold or "insufficient_history"}
    if not hold:
        try:
            plan, hold, info = review_exposure(
                plan, ctx, history, kwargs, k, risk, advisory
            )
        except (RuntimeError, ArithmeticError, ValueError, np.linalg.LinAlgError):
            hold, info = "solver_fallback", {"status": "solver_fallback"}
    risk["status"] = hold
    risk["policy_decision"] = (
        "rebalance_planned"
        if hold == "rebalance_planned"
        else "deferred_by_priority"
        if hold
        in (
            "awaiting_existing_orders",
            "cash_repair_or_exit_first",
            "no_allocatable_capital",
            "carry_unconfirmed",
        )
        else "policy_hold"
    )
    reason_map = {
        "EXIT": "exit",
        "REBALANCE": "risk",
        "RESERVE_REPAIR": "reserve_repair",
    }
    decisions = [
        sale_row(c, f.gross_sell, f.net_sell_proceeds, reason_map[f.allocation_state])
        for c, f in plan.funds.items()
        if f.gross_sell
    ]
    if plan.risk_free_gross_sell:
        s = plan.risk_free_gross_sell
        decisions.append(
            sale_row(RF, s, net_sale(s, ctx.sell_fees.get(RF, 0)), "reserve_repair")
        )
    return plan, dict(
        policy_version=POLICY_VERSION,
        rebalancing=risk,
        risk_sale_analysis=risk,
        return_adjustment_advisory=info,
        sale_decisions=decisions,
        investment_capital=k,
        carry_confirmed=ctx.carry_confirmed,
        carry_warning=None if ctx.carry_confirmed else "carry_unconfirmed",
        carry_cash=capital.carry,
        authorized_budget=capital.budget,
        pending_investment_proceeds=money(
            capital.pending
            + plan.pending_sale_proceeds
            - plan.reserve_repair_pending_proceeds
        ),
        pending_reserve_proceeds=money(
            capital.repair + plan.reserve_repair_pending_proceeds
        ),
    )
