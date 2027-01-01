"""Event-driven account unit ledger, simulation cash carryover, and cash-flow performance."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from core.domain import (
    CorporateAction,
    DistributionPolicy,
    SubstitutionGroup,
    canonical_hash,
    finite_number,
    non_negative_number,
)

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
        cls, shares: Mapping[str, float], cash: float, prices: Mapping[str, float]
    ) -> AccountUnitLedger:
        norm_shares = {
            str(c): non_negative_number(v, f"shares {c}") for c, v in shares.items()
        }
        norm_cash = non_negative_number(cash, "cash")
        wealth = (
            sum(
                s * finite_number(prices[c], f"price {c}")
                for c, s in norm_shares.items()
                if s > 1e-12
            )
            + norm_cash
        )
        return cls(shares=norm_shares, cash=norm_cash, total_units=wealth)

    def wealth(self, prices: Mapping[str, float]) -> float:
        if missing := sorted(
            c for c, s in self.shares.items() if s > 1e-12 and c not in prices
        ):
            raise ValueError("prices do not cover held assets: " + ", ".join(missing))
        return (
            sum(
                s * finite_number(prices[c], f"price {c}")
                for c, s in self.shares.items()
                if s > 1e-12
            )
            + self.cash
            + sum(self.receivables.values())
        )

    def unit_nav(self, prices: Mapping[str, float]) -> float:
        return self.wealth(prices) / self.total_units if self.total_units > 0 else 1.0

    def contribute(
        self, timestamp, amount: float, prices: Mapping[str, float]
    ) -> float:
        contrib = non_negative_number(amount, "external contribution")
        nav_before = self.unit_nav(prices)
        if contrib > 0:
            self.total_units += contrib / nav_before
            self.cash += contrib
            self.external_cash_flows.append((pd.Timestamp(timestamp), -contrib))
        return nav_before

    def withdraw(self, timestamp, amount: float, prices: Mapping[str, float]) -> float:
        w = non_negative_number(amount, "external withdrawal")
        if w > self.cash + 1e-9:
            raise ValueError("external withdrawal exceeds available cash")
        nav_before = self.unit_nav(prices)
        units = w / nav_before if nav_before > 0 else 0.0
        if units > self.total_units + 1e-9:
            raise ValueError("external withdrawal exceeds account units")
        self.cash -= w
        self.total_units -= units
        self.external_cash_flows.append((pd.Timestamp(timestamp), w))
        return nav_before

    def accrue_distribution(
        self, action: CorporateAction, *, eligible_shares: float | None = None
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
        amount = self.receivables.pop(canonical_hash(action), 0.0)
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
            sum(v for k, v in self.receivables.items() if k not in SALE_RECEIVABLE_KEYS)
        )

    def apply_execution(self, execution, prices: Mapping[str, float]) -> None:
        targets = [(c, f.executable_holding) for c, f in execution.funds.items()]
        if "RiskFree" in prices:
            targets.append(("RiskFree", execution.risk_free_after))
        for code, val in targets:
            if val <= 1e-12:
                self.shares[code] = 0.0
            else:
                price = finite_number(prices[code], f"price {code}")
                if price <= 0:
                    raise ValueError(f"price {code} must be positive")
                self.shares[code] = val / price
        self.cash = execution.cash_after
        total_p = max(0.0, float(execution.pending_sale_proceeds))
        repair_p = min(
            total_p,
            max(0.0, float(getattr(execution, "reserve_repair_pending_proceeds", 0.0))),
        )
        for key, amt in (
            (SALE_PROCEEDS_RECEIVABLE_KEY, max(0.0, total_p - repair_p)),
            (RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY, repair_p),
        ):
            if amt > 1e-12:
                self.receivables[key] = amt
            else:
                self.receivables.pop(key, None)

    def process_actions(self, actions, start, end, prices, policy="cash") -> None:
        start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
        events = []
        for action in actions:
            key = canonical_hash(action)
            if action.kind == "split":
                if action.ex_date is None:
                    raise ValueError("split ex_date is required")
                events.append((action.ex_date, 1, key, action))
                continue
            rec = action.record_date
            settle = (
                action.payment_date
                if policy == "cash"
                else (action.confirmation_date or action.payment_date)
            )
            if (
                action.ex_date is not None
                and settle is not None
                and max(action.ex_date, settle) <= start_ts
                and (rec is None or rec <= start_ts)
            ):
                continue
            if (
                rec is not None
                and action.ex_date is not None
                and min(rec, action.ex_date) > end_ts
                and (action.payment_date is None or action.payment_date > end_ts)
                and (settle is None or settle > end_ts)
            ):
                continue
            if rec is None or action.ex_date is None or action.payment_date is None:
                raise ValueError("distribution record/ex/payment dates are required")
            if (
                max(rec, action.ex_date, settle) <= start_ts
                or min(rec, action.ex_date, settle) > end_ts
            ):
                continue
            if (
                rec > action.ex_date
                or action.payment_date < action.ex_date
                or settle < action.ex_date
            ):
                raise ValueError("invalid distribution event order")
            events.extend(
                [
                    (rec, 0, key, action),
                    (action.ex_date, 2, key, action),
                    (settle, 3, key, action),
                ]
            )

        for ts, kind, key, action in sorted(events, key=lambda e: e[:3]):
            if not (start_ts < ts <= end_ts):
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
                conf_price = None
                if policy == "reinvest":
                    if (
                        ts not in prices.index
                        or action.asset_code not in prices.columns
                    ):
                        raise ValueError(
                            "exact reinvestment confirmation NAV is required"
                        )
                    conf_price = float(prices.loc[ts, action.asset_code])
                self.settle_distribution(
                    action, policy=policy, confirmation_price=conf_price
                )


# --- Simulation cash carryover & settlement ---
@dataclass(frozen=True)
class SettledProceedsSummary:
    settled_reserve_repair: float
    settled_reinvestable: float
    added_reusable_cash: float
    reusable_cash_after: float


def settle_opening_sale_proceeds(
    ledger: AccountUnitLedger, *, reusable_cash: float, minimum_cash_reserve: float
) -> SettledProceedsSummary:
    settled_repair = float(
        ledger.receivables.pop(RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY, 0.0)
    )
    settled_reinv = float(ledger.receivables.pop(SALE_PROCEEDS_RECEIVABLE_KEY, 0.0))
    ledger.cash += settled_repair
    shortfall_before = max(0.0, minimum_cash_reserve - ledger.cash)
    ledger.cash += settled_reinv
    added = max(0.0, settled_reinv - shortfall_before)
    updated = min(
        max(0.0, ledger.cash - minimum_cash_reserve), max(0.0, reusable_cash) + added
    )
    return SettledProceedsSummary(settled_repair, settled_reinv, added, updated)


def update_reusable_cash_after_execution(
    *,
    reusable_cash_before: float,
    cash_before_contribution: float,
    monthly_investment: float,
    minimum_cash_reserve: float,
    execution,
    ending_cash: float,
) -> float:
    new_auth = max(
        0.0,
        min(
            monthly_investment,
            cash_before_contribution + monthly_investment - minimum_cash_reserve,
        ),
    )
    raw = (
        max(0.0, reusable_cash_before)
        + new_auth
        + execution.reused_sale_proceeds
        - execution.total_gross_buy
        - execution.risk_free_gross_buy
    )
    return min(max(0.0, ending_cash - minimum_cash_reserve), max(0.0, raw))


def groups_for(mapping):
    grouped: dict[str, list[str]] = {}
    for code, owner in (mapping or {}).items():
        if owner:
            grouped.setdefault(owner, []).append(code)
    return tuple(
        SubstitutionGroup(owner, owner, tuple(grouped[owner]))
        for owner in sorted(grouped)
    )


class SimulationCash:
    def __init__(
        self, ledger: AccountUnitLedger, authorized: float, reserve: float, simulation
    ):
        self.settings = dict(simulation or {})
        self.authorize = self.settings.pop("authorize_next", False)
        self.reserve, self.cash, self.first, self.ledger = (
            reserve,
            authorized,
            True,
            ledger,
        )
        self.pending = self.settings.get("pending_sale_proceeds", 0.0)
        self.carry = self.settings.pop("carry_cash", 0.0)
        repair = self.settings.get("pending_reserve_proceeds", 0.0)
        if self.pending:
            ledger.receivables[SALE_PROCEEDS_RECEIVABLE_KEY] = self.pending - repair
            ledger.receivables[RESERVE_REPAIR_PROCEEDS_RECEIVABLE_KEY] = repair
            ledger.total_units += self.pending

    def open(self) -> None:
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

    def inputs(self) -> dict:
        return dict(
            self.settings, available_existing_cash=self.cash, carry_cash=self.carry
        )

    def close(self, execution) -> None:
        self.cash = execution.allocation_diagnostics["account_unspent_budget"]
        self.settings.pop("pending_sell_amounts", None)
        if not self.settings.get("carry_confirmed"):
            self.carry = 0.0
        self.settings.pop("pending_sale_proceeds", None)
        self.settings.pop("pending_reserve_proceeds", None)


# --- Cash-flow performance (XIRR / TWR) ---
def calculate_xirr(cash_flows: Iterable[tuple[object, float]]) -> float | None:
    flows = [(pd.Timestamp(dt), float(amt)) for dt, amt in cash_flows]
    if (
        not flows
        or not any(a < 0 for _, a in flows)
        or not any(a > 0 for _, a in flows)
    ):
        return None
    origin, latest = min(d for d, _ in flows), max(d for d, _ in flows)
    if (latest - origin).days == 0:
        return None

    def npv(rate: float) -> float:
        return sum(a / ((1.0 + rate) ** ((d - origin).days / 365.25)) for d, a in flows)

    lo, hi = -0.999999, 10.0
    lv, hv = npv(lo), npv(hi)
    while lv * hv > 0 and hi < 1_000_000:
        hi *= 10.0
        hv = npv(hi)
    if not np.isfinite(lv) or not np.isfinite(hv) or lv * hv > 0:
        return None
    for _ in range(160):
        mid = (lo + hi) / 2.0
        mv = npv(mid)
        if abs(mv) < 1e-10:
            return mid
        if lv * mv <= 0:
            hi, hv = mid, mv
        else:
            lo, lv = mid, mv
    return (lo + hi) / 2.0


def performance_summary(
    unit_nav: pd.Series,
    external_contributions: Iterable[tuple[object, float]],
    final_value: float,
) -> dict[str, float | None | str | int]:
    series = unit_nav.astype(float).dropna()
    flows = [(d, -abs(float(a))) for d, a in external_contributions]
    if not series.empty:
        flows.append((series.index[-1], float(final_value)))
    return {
        "fee_after_twr": float(series.iloc[-1] - 1.0) if not series.empty else 0.0,
        "xirr": calculate_xirr(flows),
        "return_frequency": "monthly",
        "drawdown_metric": "monthly_max_drawdown",
        "observations": int(len(series)),
    }
