"""Shared cash carryover and sale-proceeds settlement rules for simulations."""

from __future__ import annotations

from dataclasses import dataclass

from core.ledger import (
    AccountUnitLedger,
    RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY,
    SALE_PROCEEDS_RECEIVABLE_KEY,
)


@dataclass(frozen=True)
class SettledProceedsSummary:
    settled_reserve_repair: float
    settled_reinvestable: float
    added_reusable_cash: float
    reusable_cash_after: float


def settle_opening_sale_proceeds(
    ledger: AccountUnitLedger,
    *,
    reusable_cash: float,
    minimum_cash_reserve: float,
) -> SettledProceedsSummary:
    """Settle prior-period sale proceeds into cash without cross-contaminating buckets.

    - Reserve-repair proceeds enter Cash strictly to restore the cash reserve and
      never create reinvestment authorization.
    - Ordinary rebalance/exit proceeds enter Cash, fill any remaining reserve
      shortfall first, and only add the surplus above reserve to reusable_cash.
    """
    settled_repair = float(
        ledger.receivables.pop(RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY, 0.0)
    )
    settled_reinvestable = float(
        ledger.receivables.pop(SALE_PROCEEDS_RECEIVABLE_KEY, 0.0)
    )

    if settled_repair > 0.0:
        ledger.cash += settled_repair

    reserve_shortfall_before_reinvestable = max(0.0, minimum_cash_reserve - ledger.cash)
    if settled_reinvestable > 0.0:
        ledger.cash += settled_reinvestable

    added_reusable = max(
        0.0, settled_reinvestable - reserve_shortfall_before_reinvestable
    )
    max_reusable = max(0.0, ledger.cash - minimum_cash_reserve)
    updated_reusable = min(max_reusable, max(0.0, reusable_cash) + added_reusable)
    return SettledProceedsSummary(
        settled_reserve_repair=settled_repair,
        settled_reinvestable=settled_reinvestable,
        added_reusable_cash=added_reusable,
        reusable_cash_after=updated_reusable,
    )


def update_reusable_cash_after_execution(
    *,
    reusable_cash_before: float,
    cash_before_contribution: float,
    monthly_investment: float,
    minimum_cash_reserve: float,
    execution,
    ending_cash: float,
) -> float:
    """Carry over unspent authorized investment cash without touching idle cash or reserve.

    Cash distributions credited under ``account_distribution_policy='cash'`` are not
    passed here and therefore remain untouched in idle Cash.
    """
    new_authorized = max(
        0.0,
        min(
            monthly_investment,
            cash_before_contribution + monthly_investment - minimum_cash_reserve,
        ),
    )
    total_gross_buys = execution.total_gross_buy + execution.risk_free_gross_buy
    raw_remaining = (
        max(0.0, reusable_cash_before)
        + new_authorized
        + execution.reused_sale_proceeds
        - total_gross_buys
    )
    max_reusable = max(0.0, ending_cash - minimum_cash_reserve)
    return min(max_reusable, max(0.0, raw_remaining))
