"""S1. Group drift is eligibility, not a sell order. Base purchases are immutable."""

from dataclasses import replace
from math import sqrt
import numpy as np
import pandas as pd
from core.frontier import estimate_covariance
from core.monthly_cash import floor_cash, money, net_sale
from core.domain import asset_return_verified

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
    full = monthly.reindex(pd.period_range(monthly.index.min(), cutoff - 1, freq="M"))
    return full.pct_change(fill_method=None).iloc[1:]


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
    matrix = h.reindex(index=dates, columns=codes)
    # Never compress gaps into apparent adjacent monthly returns.
    bad = np.flatnonzero(
        ~np.isfinite(matrix.values).all(axis=1) | (matrix.values < -1).any(axis=1)
    )
    return matrix.iloc[bad[-1] + 1 :] if len(bad) else matrix


def volatility(x, cov):
    return sqrt(max(0.0, float(x @ cov @ x)))


def capacities(values, targets, owners, bought, ctx, k):
    groups = {}
    for code, v in values.items():
        group = owners.get(code, code)
        groups[group] = groups.get(group, 0) + v
    band = k * ctx.rebalance_band
    trim = band / 2 if ctx.rebalance_trim_mode == "to_band" else 0.0
    return {
        g: floor_cash(v - targets[g] - trim + 1e-9)
        for g, v in groups.items()
        if g not in bought and v > targets[g] + band + 1e-8
    }


def choose_sales(codes, assets, cov, k, target_vol, owners, limits, ctx):
    remaining = dict(limits)
    x = assets.copy() / k
    orders = {}
    while (before := volatility(x, cov)) > target_vol + EPS:
        choices = []
        for i, code in enumerate(codes):
            owner = owners.get(code, code)
            if code in orders or cov[i, i] <= 0:
                continue
            cap = min(
                remaining.get(owner, 0),
                assets[i],
                ctx.redemption_limits.get(code, assets[i]),
            )
            cents = int(round(floor_cash(cap) * 100))
            if cents <= 0:
                continue
            # q(t) = x'Cx - 2t(Cx)i + t²Cii, t in fractions of K.
            a = cov[i, i]
            b = float(cov[i] @ x)
            if b <= 0:
                continue
            points = {0, cents}
            disc = b * b - a * (before**2 - target_vol**2)
            for t in (b / a, (b - sqrt(max(0.0, disc))) / a):
                j = int(t * k * 100)
                points.update((j, j + 1))
            for j in points:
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
    # Re-evaluate after each deletion, never delete a whole batch in parallel.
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
    if not k:
        return "no_allocatable_capital"
    return None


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
            hold = "solver_fallback"
            info = {"status": hold}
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
    decisions = []
    for code, f in plan.funds.items():
        if f.gross_sell:
            decisions.append(
                sale_row(
                    code,
                    f.gross_sell,
                    f.net_sell_proceeds,
                    {
                        "EXIT": "exit",
                        "REBALANCE": "risk",
                        "RESERVE_REPAIR": "reserve_repair",
                    }[f.allocation_state],
                )
            )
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


def sale_row(code, s, net, reason):
    return dict(
        code=code, gross_sell=s, net_pending=net, fee=money(s - net), reason=reason
    )


def review_exposure(plan, ctx, history, kwargs, k, risk, advisory):
    from core.return_advisory import evaluate_adjustment

    values = {c: f.executable_holding for c, f in plan.funds.items()}
    targets = {c: f.target_holding for c, f in plan.funds.items()}
    values[RF], targets[RF] = plan.risk_free_after, plan.target_risk_free
    owners = kwargs["substitute_for"]
    bought = {owners.get(c, c) for c, f in plan.funds.items() if f.gross_buy}
    if plan.risk_free_gross_buy:
        bought.add(RF)
    caps = capacities(values, targets, owners, bought, ctx, k)
    groups = {}
    for c, v in values.items():
        g = owners.get(c, c)
        groups[g] = groups.get(g, 0) + v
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
    threshold = volatility(target, cov)
    before = volatility(assets / k, cov)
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
