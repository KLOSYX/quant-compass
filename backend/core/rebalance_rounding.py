"""Execution-lattice allocation and post-settlement rebalance verification."""

from __future__ import annotations

EXECUTION_EPSILON = 1e-9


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
    """Round legal orders then redistribute pooled fractional units to eligible receivers."""
    rounded = {code: executable(code, amount) for code, amount in proposed.items()}
    if min_purchase_amount > 0 and any(
        amount > EXECUTION_EPSILON and rounded[c] == 0 for c, amount in proposed.items()
    ):
        # Let the executor compare concentrated orders and minimum-order seeding.
        return rounded
    cash = min(max_cash_to_spend, sum(proposed.values())) - sum(rounded.values())
    net_gap = aggregate_net_gap - sum(
        amount / (1 + fees[c]) for c, amount in rounded.items()
    )
    # Keep the optimizer's substitute receiving envelope: strategic top-ups can use
    # the group's remaining gap, substitute top-ups share only its approved sub-budget.
    sub_room = {}
    owners = substitute_for or {}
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
            if cash + EXECUTION_EPSILON < amount_step:
                return rounded
            owner = owners.get(code, code)
            room = min(group_gap(owner, rounded), net_gap)
            if owner != code:
                room = min(room, sub_room[owner])
            add = min(cash, room * (1 + fees[code]))
            if add + EXECUTION_EPSILON < amount_step:
                continue
            legal = executable(code, rounded[code] + min(max_add, add))
            delta = legal - rounded[code]
            if delta <= 0:
                continue
            rounded[code] = legal
            cash -= delta
            net_delta = delta / (1 + fees[code])
            net_gap -= net_delta
            if owner != code:
                sub_room[owner] -= net_delta
    return rounded
