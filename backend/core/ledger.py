"""Event-driven account unit ledger used by portfolio simulations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import pandas as pd

from core.domain import CorporateAction, DistributionPolicy, canonical_hash
from core.validation import finite_number, non_negative_number


SALE_PROCEEDS_RECEIVABLE_KEY = "sale_proceeds"
RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY = "reserve_repair_proceeds"
SALE_RECEIVABLE_KEYS = frozenset(
    {SALE_PROCEEDS_RECEIVABLE_KEY, RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY}
)


@dataclass
class AccountUnitLedger:
    shares: dict[str, float]
    cash: float
    total_units: float
    receivables: dict[str, float] = field(default_factory=dict)
    unit_nav_history: dict[pd.Timestamp, float] = field(default_factory=dict)
    distribution_entitlements: dict[str, float] = field(default_factory=dict)
    external_cash_flows: list[tuple[pd.Timestamp, float]] = field(default_factory=list)

    @classmethod
    def initialize(
        cls,
        shares: Mapping[str, float],
        cash: float,
        prices: Mapping[str, float],
    ) -> "AccountUnitLedger":
        normalized_shares = {
            str(code): non_negative_number(value, f"shares {code}")
            for code, value in shares.items()
        }
        normalized_cash = non_negative_number(cash, "cash")
        wealth = (
            sum(
                normalized_shares[code] * finite_number(prices[code], f"price {code}")
                for code in normalized_shares
                if normalized_shares[code] > 1e-12
            )
            + normalized_cash
        )
        return cls(
            shares=normalized_shares,
            cash=normalized_cash,
            total_units=wealth,
        )

    def wealth(self, prices: Mapping[str, float]) -> float:
        missing_prices = sorted(
            code
            for code, shares in self.shares.items()
            if shares > 1e-12 and code not in prices
        )
        if missing_prices:
            raise ValueError(
                "prices do not cover held assets: " + ", ".join(missing_prices)
            )
        return (
            sum(
                shares * finite_number(prices[code], f"price {code}")
                for code, shares in self.shares.items()
                if shares > 1e-12
            )
            + self.cash
            + sum(self.receivables.values())
        )

    def unit_nav(self, prices: Mapping[str, float]) -> float:
        return self.wealth(prices) / self.total_units if self.total_units > 0 else 1.0

    def contribute(
        self, timestamp, amount: float, prices: Mapping[str, float]
    ) -> float:
        contribution = non_negative_number(amount, "external contribution")
        nav_before = self.unit_nav(prices)
        if contribution > 0:
            self.total_units += contribution / nav_before
            self.cash += contribution
            self.external_cash_flows.append((pd.Timestamp(timestamp), -contribution))
        return nav_before

    def withdraw(self, timestamp, amount: float, prices: Mapping[str, float]) -> float:
        withdrawal = non_negative_number(amount, "external withdrawal")
        if withdrawal > self.cash + 1e-9:
            raise ValueError("external withdrawal exceeds available cash")
        nav_before = self.unit_nav(prices)
        units_to_cancel = withdrawal / nav_before if nav_before > 0 else 0.0
        if units_to_cancel > self.total_units + 1e-9:
            raise ValueError("external withdrawal exceeds account units")
        self.cash -= withdrawal
        self.total_units -= units_to_cancel
        self.external_cash_flows.append((pd.Timestamp(timestamp), withdrawal))
        return nav_before

    def accrue_distribution(
        self,
        action: CorporateAction,
        *,
        eligible_shares: float | None = None,
    ) -> float:
        if action.kind != "cash_distribution":
            raise ValueError("only cash distributions can create receivables")
        shares = (
            self.shares.get(action.asset_code, 0.0)
            if eligible_shares is None
            else non_negative_number(eligible_shares, "eligible shares")
        )
        amount = shares * action.cash_per_share
        self.receivables[canonical_hash(action)] = amount
        return amount

    def settle_distribution(
        self,
        action: CorporateAction,
        *,
        policy: DistributionPolicy,
        confirmation_price: float | None = None,
    ) -> float:
        amount = self.receivables.get(canonical_hash(action), 0.0)
        if policy == "cash":
            self.cash += amount
        elif policy == "reinvest":
            price = finite_number(confirmation_price, "confirmation price")
            if price <= 0:
                raise ValueError("confirmation price must be positive")
            self.shares[action.asset_code] = (
                self.shares.get(action.asset_code, 0.0) + amount / price
            )
        else:
            raise ValueError("distribution policy must be cash or reinvest")
        self.receivables.pop(canonical_hash(action), None)
        return amount

    def apply_split(self, action: CorporateAction) -> None:
        if action.kind != "split":
            raise ValueError("only split actions can adjust shares")
        self.shares[action.asset_code] = (
            self.shares.get(action.asset_code, 0.0) * action.split_ratio
        )

    def charge_fee(self, amount: float) -> None:
        fee = non_negative_number(amount, "fee")
        if fee > self.cash + 1e-9:
            raise ValueError("fee exceeds available cash")
        self.cash -= fee

    def record(self, timestamp, prices: Mapping[str, float]) -> float:
        nav = self.unit_nav(prices)
        self.unit_nav_history[pd.Timestamp(timestamp)] = nav
        return nav

    def total_receivables(self) -> float:
        return float(sum(self.receivables.values()))

    def pending_sale_proceeds(self) -> float:
        return float(
            self.receivables.get(SALE_PROCEEDS_RECEIVABLE_KEY, 0.0)
            + self.receivables.get(RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY, 0.0)
        )

    def pending_distribution_receivables(self) -> float:
        return float(
            sum(
                amount
                for key, amount in self.receivables.items()
                if key not in SALE_RECEIVABLE_KEYS
            )
        )

    def apply_execution(self, execution, prices: Mapping[str, float]) -> None:
        """Post validated trades once; receivables never become spendable cash."""
        for code, item in execution.funds.items():
            if item.executable_holding <= 1e-12:
                self.shares[code] = 0.0
            else:
                price = finite_number(prices[code], f"price {code}")
                if price <= 0:
                    raise ValueError(f"price {code} must be positive")
                self.shares[code] = item.executable_holding / price
        if "RiskFree" in prices:
            if execution.risk_free_after <= 1e-12:
                self.shares["RiskFree"] = 0.0
            else:
                rf_price = finite_number(prices["RiskFree"], "price RiskFree")
                if rf_price <= 0:
                    raise ValueError("price RiskFree must be positive")
                self.shares["RiskFree"] = execution.risk_free_after / rf_price
        self.cash = execution.cash_after
        total_pending = max(0.0, float(execution.pending_sale_proceeds))
        repair_pending = min(
            total_pending,
            max(0.0, float(getattr(execution, "reserve_repair_pending_proceeds", 0.0))),
        )
        reinvestable_pending = max(0.0, total_pending - repair_pending)
        if reinvestable_pending > 1e-12:
            self.receivables[SALE_PROCEEDS_RECEIVABLE_KEY] = reinvestable_pending
        else:
            self.receivables.pop(SALE_PROCEEDS_RECEIVABLE_KEY, None)
        if repair_pending > 1e-12:
            self.receivables[RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY] = repair_pending
        else:
            self.receivables.pop(RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY, None)

    def process_actions(self, actions, start, end, prices, policy="cash") -> None:
        """Process events between monthly trades using observed dealing prices.

        Eligibility is recorded before a same-date month-end purchase. Events
        before the opening snapshot belong to that snapshot, not this replay.
        """
        start_ts = pd.Timestamp(start)
        end_ts = pd.Timestamp(end)
        events = []
        for action in actions:
            key = canonical_hash(action)
            if action.kind == "split":
                if action.ex_date is None:
                    raise ValueError("split ex_date is required")
                events.append((action.ex_date, 1, key, action))
                continue
            record = action.record_date
            settlement = (
                action.payment_date
                if policy == "cash"
                else action.confirmation_date or action.payment_date
            )
            # Completed historical distributions whose ex-date and settlement
            # are both on or before the opening snapshot already belong to that
            # snapshot, even when historical record_date metadata is missing.
            if (
                action.ex_date is not None
                and settlement is not None
                and max(action.ex_date, settlement) <= start_ts
                and (record is None or record <= start_ts)
            ):
                continue
            # Post-window distributions whose record and ex-dates are both strictly
            # after the replay end cannot affect eligibility, accrual, or settlement
            # inside (start, end], even if payment_date is not yet published.
            if (
                record is not None
                and action.ex_date is not None
                and min(record, action.ex_date) > end_ts
                and (action.payment_date is None or action.payment_date > end_ts)
                and (settlement is None or settlement > end_ts)
            ):
                continue
            if record is None or action.ex_date is None or action.payment_date is None:
                raise ValueError("distribution record/ex/payment dates are required")
            dates = (record, action.ex_date, settlement)
            if max(dates) <= start_ts or min(dates) > end_ts:
                continue
            if (
                record > action.ex_date
                or action.payment_date < action.ex_date
                or settlement < action.ex_date
            ):
                raise ValueError("invalid distribution event order")
            events.extend(
                [
                    (record, 0, key, action),
                    (action.ex_date, 2, key, action),
                    (
                        action.payment_date
                        if policy == "cash"
                        else action.confirmation_date or action.payment_date,
                        3,
                        key,
                        action,
                    ),
                ]
            )
        for timestamp, kind, key, action in sorted(events, key=lambda event: event[:3]):
            if not (pd.Timestamp(start) < timestamp <= pd.Timestamp(end)):
                continue
            if kind == 0:
                self.distribution_entitlements[key] = self.shares.get(
                    action.asset_code, 0.0
                )
            elif kind == 1:
                self.apply_split(action)
            elif kind == 2:
                if key not in self.distribution_entitlements:
                    raise ValueError(
                        "opening distribution entitlement is unknown; start replay before record date"
                    )
                self.accrue_distribution(
                    action, eligible_shares=self.distribution_entitlements[key]
                )
            elif key in self.receivables:
                confirmation_price = None
                if policy == "reinvest":
                    if (
                        timestamp not in prices.index
                        or action.asset_code not in prices.columns
                    ):
                        raise ValueError(
                            "exact reinvestment confirmation NAV is required"
                        )
                    confirmation_price = float(prices.loc[timestamp, action.asset_code])
                self.settle_distribution(
                    action, policy=policy, confirmation_price=confirmation_price
                )
