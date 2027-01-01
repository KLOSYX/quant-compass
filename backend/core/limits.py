"""Order step rounding, period purchase limits, daily decomposition, and remainder distribution."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import math

from core.domain import non_negative_number

LIMIT_EPSILON = 1e-9


def _round_to_step(amount: float, amount_step: float, rounding) -> float:
    if not math.isfinite(amount) or amount <= 1e-12:
        return 0.0
    step = Decimal(str(amount_step))
    q = (Decimal(str(round(float(amount), 10))) / step).to_integral_value(
        rounding=rounding
    )
    return max(0.0, float(q * step))


def executable_single_order(
    amount: float, *, min_purchase_amount: float = 0.0, amount_step: float = 0.01
) -> float:
    rounded = _round_to_step(amount, amount_step, ROUND_FLOOR)
    return 0.0 if rounded + 1e-12 < min_purchase_amount else rounded


def _ceil_to_step(amount: float, amount_step: float) -> float:
    return _round_to_step(amount, amount_step, ROUND_CEILING)


def _norm_limit(limit_config) -> dict | None:
    if limit_config is None:
        return None
    if hasattr(limit_config, "model_dump"):
        return limit_config.model_dump()
    return limit_config.dict() if hasattr(limit_config, "dict") else dict(limit_config)


def _parse_limit_caps(cfg: dict, planned_purchase_days: int | None):
    days = 21 if planned_purchase_days is None else int(planned_purchase_days)
    if days < 1:
        raise ValueError("planned_purchase_days must be at least 1")
    daily = (
        non_negative_number(cfg["daily_limit"], "daily investment limit")
        if cfg.get("daily_limit") not in (None, "")
        else None
    )
    d_used = (
        non_negative_number(cfg.get("daily_used", 0), "daily used limit")
        if daily is not None
        else 0.0
    )
    monthly = (
        non_negative_number(cfg["monthly_limit"], "monthly investment limit")
        if cfg.get("monthly_limit") not in (None, "")
        else None
    )
    m_used = (
        non_negative_number(cfg.get("monthly_used", 0), "monthly used limit")
        if monthly is not None
        else 0.0
    )
    return days, daily, d_used, monthly, m_used


def monthly_investment_limit(
    limit_config, timestamp=None, *, planned_purchase_days=None
) -> float:
    if (cfg := _norm_limit(limit_config)) is None:
        return math.inf
    days, daily, d_used, monthly, m_used = _parse_limit_caps(cfg, planned_purchase_days)
    caps = [
        *([] if daily is None else [max(0.0, daily * days - d_used)]),
        *([] if monthly is None else [max(0.0, monthly - m_used)]),
    ]
    return min(caps) if caps else math.inf


def decompose_legal_daily_orders(
    total_gross: float,
    day_caps: list[float],
    *,
    min_purchase_amount: float = 0.0,
    amount_step: float = 0.01,
) -> list[float] | None:
    if total_gross <= 1e-12:
        return [0.0] * len(day_caps)
    target = executable_single_order(total_gross, amount_step=amount_step)
    min_order = _ceil_to_step(min_purchase_amount, amount_step)
    if abs(target - total_gross) > 1e-6 or target + 1e-12 < min_order:
        return None
    exec_caps = [
        executable_single_order(
            c, min_purchase_amount=min_purchase_amount, amount_step=amount_step
        )
        for c in day_caps
    ]
    usable = [i for i, c in enumerate(exec_caps) if c > 1e-12]
    chosen = None
    for m in range(1, len(usable) + 1):
        if target + 1e-12 < m * min_order:
            break
        for cand in (
            usable[:m],
            sorted(sorted(usable, key=lambda i: (-exec_caps[i], i))[:m]),
        ):
            if sum(exec_caps[i] for i in cand) + 1e-12 >= target:
                chosen = cand
                break
        if chosen is not None:
            break
    if chosen is None:
        return None
    orders = [0.0] * len(day_caps)
    for i in chosen:
        orders[i] = min_order
    rem = max(0.0, target - len(chosen) * min_order)
    for i in chosen:
        if rem <= 1e-12:
            break
        add = executable_single_order(
            min(rem, max(0.0, exec_caps[i] - orders[i])), amount_step=amount_step
        )
        orders[i] += add
        rem = max(0.0, rem - add)
    return None if rem > 1e-6 else orders


def max_executable_period_buy(
    requested_gross: float,
    limit_config,
    *,
    timestamp=None,
    buy_fee_rate: float = 0.0,
    planned_purchase_days: int | None = None,
    min_purchase_amount: float = 0.0,
    amount_step: float = 0.01,
    prior_gross_buy: float = 0.0,
) -> float:
    if requested_gross <= 1e-12:
        return 0.0
    cfg = _norm_limit(limit_config)
    prior = non_negative_number(
        prior_gross_buy + float((cfg or {}).get("prior_gross_buy", 0.0)),
        "prior gross buy",
    )
    if cfg is None:
        return (
            math.inf
            if not math.isfinite(requested_gross)
            else executable_single_order(
                requested_gross,
                min_purchase_amount=min_purchase_amount,
                amount_step=amount_step,
            )
        )
    days, daily, d_used, monthly, m_used = _parse_limit_caps(cfg, planned_purchase_days)
    scale = 1.0 + buy_fee_rate if cfg.get("limit_basis") == "net_asset_add" else 1.0
    monthly_cap = (
        max(0.0, max(0.0, monthly - m_used) * scale - prior)
        if monthly is not None
        else math.inf
    )
    if daily is None:
        capped = min(requested_gross, monthly_cap)
        return (
            math.inf
            if not math.isfinite(capped)
            else executable_single_order(
                capped, min_purchase_amount=min_purchase_amount, amount_step=amount_step
            )
        )

    day_caps = [max(0.0, daily - d_used) * scale, *([daily * scale] * (days - 1))]
    if prior > 1e-12:
        prior_orders = decompose_legal_daily_orders(
            prior,
            day_caps,
            min_purchase_amount=min_purchase_amount,
            amount_step=amount_step,
        )
        if prior_orders is None:
            return 0.0
        day_caps = [max(0.0, c - u) for c, u in zip(day_caps, prior_orders)]
    usable = sorted(
        (
            c
            for cap in day_caps
            if (
                c := executable_single_order(
                    cap,
                    min_purchase_amount=min_purchase_amount,
                    amount_step=amount_step,
                )
            )
            > 1e-12
        ),
        reverse=True,
    )
    if not usable:
        return 0.0
    target_stepped = executable_single_order(
        min(requested_gross, monthly_cap, sum(usable)), amount_step=amount_step
    )
    min_order = _ceil_to_step(min_purchase_amount, amount_step)
    if target_stepped + 1e-12 < min_order:
        return 0.0
    best = prefix = 0.0
    for count, cap in enumerate(usable, 1):
        prefix += cap
        if target_stepped + 1e-12 < count * min_order:
            break
        best = max(best, min(target_stepped, prefix))
    return max(0.0, best)


def effective_period_gross_limit(limit_config, **kwargs) -> float:
    return max_executable_period_buy(math.inf, limit_config, **kwargs)


def get_monthly_investment_limits(
    fund_codes,
    fund_investment_limits: Mapping[str, object] | None,
    timestamp=None,
    *,
    planned_purchase_days: int | None = None,
) -> dict[str, float]:
    limits = fund_investment_limits or {}
    return {
        c: monthly_investment_limit(
            limits.get(c), timestamp, planned_purchase_days=planned_purchase_days
        )
        for c in fund_codes
    }


def distribute_step_rounding_remainder(
    proposed,
    *,
    executable,
    max_cash_to_spend,
    aggregate_net_gap,
    fees,
    group_gap,
    substitute_for,
    amount_step,
    min_purchase_amount,
):
    rounded = {c: executable(c, amt) for c, amt in proposed.items()}
    if min_purchase_amount > 0 and any(
        amt > LIMIT_EPSILON and rounded[c] == 0 for c, amt in proposed.items()
    ):
        return rounded
    cash = min(max_cash_to_spend, sum(proposed.values())) - sum(rounded.values())
    net_gap = aggregate_net_gap - sum(amt / (1 + fees[c]) for c, amt in rounded.items())
    owners = substitute_for or {}
    sub_room: dict[str, float] = {}
    for code, owner in owners.items():
        sub_room[owner] = sub_room.get(owner, 0.0) + (
            proposed.get(code, 0) - rounded.get(code, 0)
        ) / (1 + fees[code])
    ranking = sorted(
        (c for c in proposed if proposed[c] > 0),
        key=lambda c: (
            -(proposed[c] - rounded[c]),
            -group_gap(owners.get(c, c), rounded),
            c,
        ),
    )
    for max_add in (amount_step, float("inf")):
        if max_add > amount_step:
            ranking.sort(key=lambda c: -group_gap(owners.get(c, c), rounded))
        for code in ranking:
            if cash + LIMIT_EPSILON < amount_step:
                return rounded
            owner = owners.get(code, code)
            room = min(
                group_gap(owner, rounded),
                net_gap,
                *([sub_room[owner]] if owner != code else []),
            )
            if (
                add := min(cash, room * (1 + fees[code]))
            ) + LIMIT_EPSILON < amount_step:
                continue
            legal = executable(code, rounded[code] + min(max_add, add))
            if (delta := legal - rounded[code]) <= 0:
                continue
            rounded[code], cash = legal, cash - delta
            net_delta = delta / (1 + fees[code])
            net_gap -= net_delta
            if owner != code:
                sub_room[owner] -= net_delta
    return rounded


def concentrated_min_buy(
    codes,
    sub_codes,
    weights,
    targets,
    buy_rates,
    max_cash,
    agg_gap,
    min_purch,
    step,
    baseline,
    executable,
    group_holding,
):
    def l1(buys):
        return float(
            sum(
                abs(group_holding(c, buys) - targets[c])
                for c in codes
                if c not in sub_codes
            )
        )

    def fill(seed, cap_each=None):
        plan = dict(seed)
        rc = max(0.0, max_cash - sum(plan.values()))
        ra = max(
            0.0, agg_gap - sum(plan.get(c, 0.0) / (1.0 + buy_rates[c]) for c in codes)
        )
        elig = sorted(
            (
                (c, g, buy_rates[c])
                for c in codes
                if c not in sub_codes
                and weights[c] > LIMIT_EPSILON
                and (g := targets[c] - group_holding(c, plan)) > LIMIT_EPSILON
            ),
            key=lambda x: (-x[1], x[2], x[0]),
        )
        for c, gap, fee in elig:
            if (
                rc <= LIMIT_EPSILON
                or ra <= LIMIT_EPSILON
                or (cap_each is not None and rc + LIMIT_EPSILON < cap_each)
            ):
                break
            cap = min(rc, gap * (1.0 + fee), ra * (1.0 + fee))
            if cap_each is not None and cap + LIMIT_EPSILON < cap_each:
                continue
            cur = plan.get(c, 0.0)
            req = min(cap_each, cap) if cap_each is not None else cur + cap
            if (added := max(0.0, (feas := executable(c, req)) - cur)) > LIMIT_EPSILON:
                plan[c] = feas
                rc, ra = max(0.0, rc - added), max(0.0, ra - added / (1.0 + fee))
        return plan

    seeded = fill(dict.fromkeys(codes, 0.0), cap_each=_ceil_to_step(min_purch, step))
    best, best_key = dict(baseline), (l1(baseline), -sum(baseline.values()))
    for cand in (fill(baseline), fill(seeded)):
        ck = (l1(cand), -sum(cand.values()))
        if ck[0] < best_key[0] - 1e-6 or (
            abs(ck[0] - best_key[0]) <= 1e-6 and ck[1] < best_key[1] - 1e-6
        ):
            best, best_key = cand, ck
    return best, best != baseline
