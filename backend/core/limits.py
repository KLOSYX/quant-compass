from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import math
from typing import Dict, Mapping, Optional

from core.validation import non_negative_number


def executable_single_order(
    amount: float,
    *,
    min_purchase_amount: float = 0.0,
    amount_step: float = 0.01,
) -> float:
    """Round a single order down to amount_step and enforce min_purchase_amount."""
    if not math.isfinite(amount) or amount <= 1e-12:
        return 0.0
    step = Decimal(str(amount_step))
    rounded = float(
        (Decimal(str(round(float(amount), 10))) / step).to_integral_value(
            rounding=ROUND_FLOOR
        )
        * step
    )
    if rounded + 1e-12 < min_purchase_amount:
        return 0.0
    return max(0.0, rounded)


def _ceil_to_step(amount: float, amount_step: float) -> float:
    if amount <= 1e-12:
        return 0.0
    step = Decimal(str(amount_step))
    return float(
        (Decimal(str(round(float(amount), 10))) / step).to_integral_value(
            rounding=ROUND_CEILING
        )
        * step
    )


def _normalize_limit_config(limit_config) -> dict | None:
    if limit_config is None:
        return None
    return (
        limit_config.model_dump()
        if hasattr(limit_config, "model_dump")
        else dict(limit_config)
    )


def monthly_investment_limit(
    limit_config, timestamp, *, planned_purchase_days=None
) -> float:
    """Approximate period capacity using user-configured trading days, not a calendar."""
    config = _normalize_limit_config(limit_config)
    if config is None:
        return math.inf
    days = 21 if planned_purchase_days is None else int(planned_purchase_days)
    if days < 1:
        raise ValueError("planned_purchase_days must be at least 1")
    candidates = []
    if config.get("daily_limit") not in (None, ""):
        daily = non_negative_number(config["daily_limit"], "daily investment limit")
        used = non_negative_number(config.get("daily_used", 0), "daily used limit")
        candidates.append(max(0.0, daily * days - used))
    if config.get("monthly_limit") not in (None, ""):
        monthly = non_negative_number(
            config["monthly_limit"], "monthly investment limit"
        )
        used = non_negative_number(config.get("monthly_used", 0), "monthly used limit")
        candidates.append(max(0.0, monthly - used))
    return min(candidates) if candidates else math.inf


def decompose_legal_daily_orders(
    total_gross: float,
    day_caps: list[float],
    *,
    min_purchase_amount: float = 0.0,
    amount_step: float = 0.01,
) -> list[float] | None:
    """Decompose total_gross into legal per-day orders using the fewest earliest days.

    Every non-zero daily order satisfies min_purchase_amount <= x_i <= day_caps[i]
    and is an exact multiple of amount_step. Returns None if infeasible.
    """
    if total_gross <= 1e-12:
        return [0.0] * len(day_caps)
    target = executable_single_order(
        total_gross,
        min_purchase_amount=0.0,
        amount_step=amount_step,
    )
    if abs(target - total_gross) > 1e-6:
        return None
    min_order = _ceil_to_step(min_purchase_amount, amount_step)
    if target + 1e-12 < min_order:
        return None

    exec_caps = [
        executable_single_order(
            cap,
            min_purchase_amount=min_purchase_amount,
            amount_step=amount_step,
        )
        for cap in day_caps
    ]
    # Pick earliest usable days (tie-break by cap descending if needed to pack into fewest days).
    usable_indices = [idx for idx, cap in enumerate(exec_caps) if cap > 1e-12]
    if not usable_indices:
        return None

    # Find the smallest number of days m that can legally realize target.
    chosen_indices: list[int] | None = None
    for m in range(1, len(usable_indices) + 1):
        low = m * min_order
        if target + 1e-12 < low:
            break
        # Prefer earliest m usable days if they have enough capacity; otherwise
        # take top-capacity days preserving earliest-day priority.
        earliest_m = usable_indices[:m]
        if sum(exec_caps[i] for i in earliest_m) + 1e-12 >= target:
            chosen_indices = earliest_m
            break
        top_m = sorted(usable_indices, key=lambda i: (-exec_caps[i], i))[:m]
        if sum(exec_caps[i] for i in top_m) + 1e-12 >= target:
            chosen_indices = sorted(top_m)
            break

    if chosen_indices is None:
        return None

    orders = [0.0] * len(day_caps)
    for idx in chosen_indices:
        orders[idx] = min_order
    remaining = max(0.0, target - len(chosen_indices) * min_order)
    for idx in chosen_indices:
        if remaining <= 1e-12:
            break
        room = max(0.0, exec_caps[idx] - orders[idx])
        add = executable_single_order(
            min(remaining, room),
            min_purchase_amount=0.0,
            amount_step=amount_step,
        )
        orders[idx] += add
        remaining = max(0.0, remaining - add)
    if remaining > 1e-6:
        return None
    return orders


def max_executable_period_buy(
    requested_gross: float,
    limit_config,
    *,
    timestamp,
    buy_fee_rate: float = 0.0,
    planned_purchase_days: int | None = None,
    min_purchase_amount: float = 0.0,
    amount_step: float = 0.01,
    prior_gross_buy: float = 0.0,
) -> float:
    """Return the largest gross buy <= requested_gross realizable as legal daily orders.

    When a daily_limit is configured, each trading day's order must independently
    satisfy min_purchase_amount and amount_step before aggregating across the
    user-configured planned_purchase_days. Any prior_gross_buy from Stage 1 is
    deducted strictly as legal daily orders so Stage 2 uses true remaining daily caps.
    """
    if requested_gross <= 1e-12:
        return 0.0
    config = _normalize_limit_config(limit_config)
    prior = non_negative_number(
        prior_gross_buy + float((config or {}).get("prior_gross_buy", 0.0)),
        "prior gross buy",
    )
    if config is None:
        if not math.isfinite(requested_gross):
            return math.inf
        return executable_single_order(
            requested_gross,
            min_purchase_amount=min_purchase_amount,
            amount_step=amount_step,
        )

    days = 21 if planned_purchase_days is None else int(planned_purchase_days)
    if days < 1:
        raise ValueError("planned_purchase_days must be at least 1")

    basis_scale = (
        1.0 + buy_fee_rate if config.get("limit_basis") == "net_asset_add" else 1.0
    )

    monthly_cap = math.inf
    if config.get("monthly_limit") not in (None, ""):
        monthly = non_negative_number(
            config["monthly_limit"], "monthly investment limit"
        )
        monthly_used = non_negative_number(
            config.get("monthly_used", 0), "monthly used limit"
        )
        monthly_cap = max(0.0, max(0.0, monthly - monthly_used) * basis_scale - prior)

    has_daily = config.get("daily_limit") not in (None, "")
    if not has_daily:
        capped = min(requested_gross, monthly_cap)
        if not math.isfinite(capped):
            return math.inf
        return executable_single_order(
            capped,
            min_purchase_amount=min_purchase_amount,
            amount_step=amount_step,
        )

    daily = non_negative_number(config["daily_limit"], "daily investment limit")
    daily_used = non_negative_number(config.get("daily_used", 0), "daily used limit")
    day1_gross = max(0.0, daily - daily_used) * basis_scale
    other_day_gross = daily * basis_scale
    day_caps = [day1_gross, *([other_day_gross] * (days - 1))]

    # Deduct Stage 1 prior_gross_buy strictly as legal daily batches so each day's
    # remaining capacity reflects executable Stage 1 orders rather than invalid splits.
    if prior > 1e-12:
        prior_orders = decompose_legal_daily_orders(
            prior,
            day_caps,
            min_purchase_amount=min_purchase_amount,
            amount_step=amount_step,
        )
        if prior_orders is None:
            return 0.0
        day_caps = [max(0.0, cap - used) for cap, used in zip(day_caps, prior_orders)]

    usable_day_exec_caps = sorted(
        (
            executable_single_order(
                cap,
                min_purchase_amount=min_purchase_amount,
                amount_step=amount_step,
            )
            for cap in day_caps
        ),
        reverse=True,
    )
    usable_day_exec_caps = [cap for cap in usable_day_exec_caps if cap > 1e-12]
    if not usable_day_exec_caps:
        return 0.0

    period_cap = min(monthly_cap, sum(usable_day_exec_caps))
    target = min(requested_gross, period_cap)
    if target <= 1e-12:
        return 0.0

    target_stepped = executable_single_order(
        target,
        min_purchase_amount=0.0,
        amount_step=amount_step,
    )
    min_order = _ceil_to_step(min_purchase_amount, amount_step)
    if target_stepped + 1e-12 < min_order:
        return 0.0

    # Any multiple of amount_step in [m * min_order, sum(top m caps)] is
    # realizable as m legal daily orders. Pick the largest feasible total.
    best = 0.0
    prefix_sum = 0.0
    for order_count, cap in enumerate(usable_day_exec_caps, start=1):
        prefix_sum += cap
        low = order_count * min_order
        if target_stepped + 1e-12 < low:
            break
        candidate = min(target_stepped, prefix_sum)
        if candidate > best:
            best = candidate
    return max(0.0, best)


def effective_period_gross_limit(
    limit_config,
    *,
    timestamp,
    buy_fee_rate: float = 0.0,
    planned_purchase_days: int | None = None,
    min_purchase_amount: float = 0.0,
    amount_step: float = 0.01,
    prior_gross_buy: float = 0.0,
) -> float:
    """Upper bound on gross cash out over the planning period respecting daily order rules."""
    return max_executable_period_buy(
        math.inf,
        limit_config,
        timestamp=timestamp,
        buy_fee_rate=buy_fee_rate,
        planned_purchase_days=planned_purchase_days,
        min_purchase_amount=min_purchase_amount,
        amount_step=amount_step,
        prior_gross_buy=prior_gross_buy,
    )


def get_monthly_investment_limits(
    fund_codes,
    fund_investment_limits: Optional[Mapping[str, object]],
    timestamp,
    *,
    planned_purchase_days: int | None = None,
) -> Dict[str, float]:
    limits = fund_investment_limits or {}
    return {
        code: monthly_investment_limit(
            limits.get(code),
            timestamp,
            planned_purchase_days=planned_purchase_days,
        )
        for code in fund_codes
    }
