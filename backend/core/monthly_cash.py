"""Cent settlement and cash authorizations. Cash tags are never assets."""

from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR, ROUND_CEILING
from dataclasses import dataclass


def money(v, rounding=ROUND_HALF_UP):
    return float(Decimal(str(v)).quantize(Decimal("0.01"), rounding=rounding))


def floor_cash(v):
    return money(v, ROUND_FLOOR)


def net_buy(gross, rate):
    return money(Decimal(str(gross)) / (1 + Decimal(str(rate))))


def net_sale(gross, rate):
    g = Decimal(str(money(gross)))
    return money(g - Decimal(str(money(g * Decimal(str(rate))))))


def repair_gross(need, rate):
    return money(Decimal(str(need)) / (1 - Decimal(str(rate))), ROUND_CEILING)


def minimum_sale(buy, upper, fee):
    lo, hi = 0, round(100 * upper)
    while lo < hi:
        mid = (lo + hi) // 2
        if net_sale(mid / 100, fee) >= buy:
            hi = mid
        else:
            lo = mid + 1
    return lo / 100


@dataclass(frozen=True)
class Capital:
    budget: float
    base: float
    carry: float
    deficit: float
    pending: float
    repair: float


def capital_for(state, context):
    c, m, a, r = (
        state.cash,
        context.monthly_budget,
        context.available_existing_cash,
        context.minimum_cash_reserve,
    )
    budget = min(m + a, max(0, c + m - r))
    if (
        a > c + 1e-9
        or context.carry_cash > min(c - a, max(0, c + m - r - budget)) + 1e-8
    ):
        raise ValueError(
            "carry_cash or available_existing_cash cannot exceed available cash after reserve"
        )
    carry = context.carry_cash if context.carry_confirmed else 0.0
    deficit = max(0, r - c - m)
    repair = context.pending_reserve_proceeds
    pending = context.pending_sale_proceeds - repair
    base = max(
        0,
        sum(state.holdings.values())
        + budget
        + carry
        + pending
        - max(0, deficit - repair),
    )
    return Capital(budget, base, carry, deficit, pending, repair)


def repair_sales(codes, sellable, sales, fees, required, pending, rf_fee):
    rates = {**fees, "RiskFree": rf_fee}
    need = money(
        required
        - sum(net_sale(v, rates[k]) for k, v in pending.items())
        - sum(net_sale(v, rates[k]) for k, v in sales.items())
    )
    repairs = {}
    for code in ["RiskFree", *sorted(codes, key=lambda k: (rates[k], k))]:
        if need <= 0:
            break
        if sales.get(code, 0) > 0 or pending.get(code, 0) > 0:
            continue
        gross = min(floor_cash(sellable[code]), repair_gross(need, rates[code]))
        if gross > 0:
            repairs[code] = gross
            need = money(need - net_sale(gross, rates[code]))
    return repairs, sum(net_sale(g, rates[k]) for k, g in repairs.items()), max(0, need)


def policy_inputs(request):
    return dict(
        carry_cash=request.carry_cash,
        carry_confirmed=request.carry_confirmed,
        pending_sale_proceeds=request.pending_sale_proceeds
        + request.pending_investment_proceeds
        + request.pending_reserve_proceeds,
        pending_reserve_proceeds=request.pending_sale_proceeds
        + request.pending_reserve_proceeds,
        estimation_window=request.estimation_window,
        risk_free_rate=request.risk_free_rate,
    )


def simulation_inputs(request):
    return dict(
        **policy_inputs(request),
        authorize_next=request.authorize_settled_next_period,
        pending_sell_amounts=request.pending_sell_amounts,
    )
