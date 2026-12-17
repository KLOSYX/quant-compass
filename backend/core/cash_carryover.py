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


def groups_for(mapping):
    from core.domain import SubstitutionGroup

    grouped = {}
    for code, owner in (mapping or {}).items():
        if owner:
            grouped.setdefault(owner, []).append(code)
    return tuple(
        SubstitutionGroup(owner, owner, tuple(grouped[owner]))
        for owner in sorted(grouped)
    )


class SimulationCash:
    """One simulation book, independent of real accounts and of other baselines."""

    def __init__(self, ledger, authorized, reserve, simulation):
        self.settings = dict(simulation or {})
        self.authorize = self.settings.pop("authorize_next", False)
        self.reserve = reserve
        self.cash = authorized
        self.first = True
        self.ledger = ledger
        self.pending = self.settings.get("pending_sale_proceeds", 0.0)
        # Pass even unconfirmed inputs to capital_for for first-period validation.
        self.carry = self.settings.pop("carry_cash", 0.0)
        repair = self.settings.get("pending_reserve_proceeds", 0.0)
        if self.pending:
            ledger.receivables[SALE_PROCEEDS_RECEIVABLE_KEY] = self.pending - repair
            ledger.receivables[RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY] = repair
            ledger.total_units += self.pending

    def open(self):
        if not self.first:
            settled = settle_opening_sale_proceeds(
                self.ledger, reusable_cash=self.cash, minimum_cash_reserve=self.reserve
            )
            self.cash = settled.reusable_cash_after
            if not self.authorize:
                self.cash = max(0.0, self.cash - settled.added_reusable_cash)
                self.carry += settled.added_reusable_cash
            self.carry = min(
                self.carry, max(0.0, self.ledger.cash - self.reserve - self.cash)
            )
        self.first = False

    def inputs(self):
        return dict(
            self.settings, available_existing_cash=self.cash, carry_cash=self.carry
        )

    def close(self, execution):
        self.cash = execution.allocation_diagnostics["account_unspent_budget"]
        # An open order is an instruction, not a fill. Assume it lapses at
        # period end without generating cash or removing any shares.
        self.settings.pop("pending_sell_amounts", None)
        if not self.settings.get("carry_confirmed"):
            self.carry = 0.0
        self.settings.pop("pending_sale_proceeds", None)
        self.settings.pop("pending_reserve_proceeds", None)
