"""Deterministic decision contract shared by online and replay callers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date

import pandas as pd

from core.domain import (
    MarketSnapshot,
    SubstitutionGroup,
    asset_return_verified,
    canonical_hash,
    non_negative_number,
    required_return_quality,
    unit_interval_number,
)
from core.execution import (
    EXECUTION_EPSILON,
    ExecutionResult,
    capital_for,
    execute_monthly_plan,
)
from core.rebalancing import review_month, snapshot_returns
from core.risk import decompose_selected_weights

DECISION_ENGINE_VERSION = "5.0"


@dataclass(frozen=True)
class PortfolioState:
    holdings: Mapping[str, float]
    cash: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "holdings",
            {
                c: non_negative_number(v, f"holding {c}")
                for c, v in self.holdings.items()
            },
        )
        object.__setattr__(self, "cash", non_negative_number(self.cash, "cash"))


@dataclass(frozen=True)
class StrategySpec:
    policy_id: str
    target_weights: Mapping[str, float]

    def __post_init__(self) -> None:
        if not self.policy_id:
            raise ValueError("strategy policy id is required")


@dataclass(frozen=True)
class ExecutionContext:
    monthly_budget: float
    buy_fees: Mapping[str, float] = field(default_factory=dict)
    sell_fees: Mapping[str, float] = field(default_factory=dict)
    investment_limits: Mapping[str, object] = field(default_factory=dict)
    substitution_groups: tuple[SubstitutionGroup, ...] = ()
    minimum_cash_reserve: float = 0.0
    allow_sales: bool = False
    repair_cash_reserve: bool = True
    exit_fund_codes: tuple[str, ...] = ()
    reuse_settled_sale_proceeds: bool = False
    min_purchase_amount: float = 0.0
    amount_step: float = 0.01
    planning_period_days: int = 30
    planned_purchase_days: int | None = None
    allocation_method: str = "proportional_gap"
    execution_covariance: pd.DataFrame | None = None
    rebalance_enabled: bool = True
    rebalance_band: float = 0.02
    available_existing_cash: float = 0.0
    pending_sale_proceeds: float = 0.0
    pending_reserve_proceeds: float = 0.0
    carry_cash: float = 0.0
    carry_confirmed: bool = False
    estimation_window: int = 36
    risk_free_rate: float | None = None
    pending_sell_amounts: Mapping[str, float] = field(default_factory=dict)
    redemption_limits: Mapping[str, float] = field(default_factory=dict)
    planned_purchase_dates: tuple = ()
    business_date: date | None = None
    group_rebalance_trim_mode: str | None = None
    rebalance_trim_mode: str = "to_band"

    def __post_init__(self) -> None:
        for name in (
            "monthly_budget",
            "minimum_cash_reserve",
            "min_purchase_amount",
            "amount_step",
            "available_existing_cash",
            "pending_sale_proceeds",
            "carry_cash",
            "pending_reserve_proceeds",
        ):
            object.__setattr__(
                self, name, non_negative_number(getattr(self, name), name)
            )
        if self.pending_reserve_proceeds > self.pending_sale_proceeds:
            raise ValueError("pending_reserve_proceeds exceeds total pending")
        mode = self.group_rebalance_trim_mode or self.rebalance_trim_mode
        if mode not in {"to_band", "to_target"}:
            raise ValueError("invalid rebalance_trim_mode")
        object.__setattr__(self, "rebalance_trim_mode", mode)
        unit_interval_number(self.rebalance_band, "rebalance_band")
        owners: dict[str, str] = {}
        for grp in self.substitution_groups:
            for sub in grp.substitutes:
                if sub in owners:
                    raise ValueError(
                        f"substitute {sub} belongs to overlapping groups {owners[sub]} and {grp.group_id}"
                    )
                owners[sub] = grp.group_id


@dataclass(frozen=True)
class DecisionInput:
    as_of: pd.Timestamp
    portfolio_state: PortfolioState
    market_snapshot: MarketSnapshot
    strategy_spec: StrategySpec
    execution_context: ExecutionContext

    def __post_init__(self) -> None:
        object.__setattr__(self, "as_of", pd.Timestamp(self.as_of))


@dataclass(frozen=True)
class DecisionResult:
    strategy_policy_id: str
    strategy_spec_hash: str
    market_snapshot_hash: str
    portfolio_state_hash: str
    decision_engine_version: str
    solver_version: str
    signal_cutoff: pd.Timestamp
    target_allocation: Mapping[str, float]
    execution_plan: ExecutionResult
    constraint_residuals: Mapping[str, float | bool]
    warnings: tuple[str, ...]
    decision_readiness: str


def plan_month(
    *,
    columns,
    state: PortfolioState,
    strategy: StrategySpec,
    context: ExecutionContext,
    as_of,
    monthly_returns=None,
    advisory=True,
) -> ExecutionResult:
    selected = decompose_selected_weights(dict(strategy.target_weights), columns)
    base_ratio, base_safe = (
        float(selected["base_non_riskfree_fund_ratio"]),
        float(selected["base_risk_free_ratio"]),
    )
    holdings = dict(state.holdings)
    current_rf = holdings.pop("RiskFree", 0.0)
    total_wealth = (
        sum(holdings.values())
        + current_rf
        + state.cash
        + context.monthly_budget
        + context.pending_sale_proceeds
    )
    capital_info = capital_for(state, context)
    risky_weights = selected["risky_weights"]
    target_total = capital_info.base * base_ratio
    targets = {
        c: target_total * float(risky_weights.get(c, 0.0)) for c in risky_weights.index
    }
    sub_for = {
        s: g.primary_fund for g in context.substitution_groups for s in g.substitutes
    }
    target_rf = capital_info.base * base_safe
    target_cash = max(0.0, total_wealth - target_total - target_rf)

    purchase_days = (
        21 if context.planned_purchase_days is None else context.planned_purchase_days
    )
    if context.planned_purchase_dates:
        dates = [pd.Timestamp(v).date() for v in context.planned_purchase_dates]
        today = (
            context.business_date
            if context.business_date is not None
            else pd.Timestamp(as_of).date()
        )
        end_bound = (
            pd.Timestamp(today) + pd.Timedelta(days=int(context.planning_period_days))
        ).date()
        if len(set(dates)) != len(dates) or any(
            d < today or d >= end_bound for d in dates
        ):
            raise ValueError(
                "purchase dates must be distinct dates within the planning period"
            )
        purchase_days = len(dates)
    if purchase_days > context.planning_period_days or context.planning_period_days < 1:
        raise ValueError("planned_purchase_days cannot exceed planning_period_days")

    exits = tuple(dict.fromkeys(str(c) for c in context.exit_fund_codes))
    eff_limits = {
        **context.investment_limits,
        **{c: {"monthly_limit": 0.0, "limit_basis": "gross_cash_out"} for c in exits},
    }
    kwargs = dict(
        fund_codes=list(risky_weights.index),
        current_holdings=holdings,
        target_holdings=targets,
        target_weights=risky_weights.to_dict(),
        current_cash=state.cash,
        monthly_budget=context.monthly_budget,
        buy_fees=dict(context.buy_fees),
        sell_fees=dict(context.sell_fees),
        investment_limits=eff_limits,
        timestamp=as_of,
        minimum_cash_reserve=context.minimum_cash_reserve,
        exit_fund_codes=exits if context.allow_sales else (),
        reuse_settled_sale_proceeds=context.reuse_settled_sale_proceeds,
        current_risk_free=current_rf,
        target_risk_free=target_rf,
        target_cash=target_cash,
        can_manage_risk_free=False,
        independent_gaps=True,
        target_has_risk_free=base_safe > 0,
        allocation_method=context.allocation_method,
        execution_covariance=context.execution_covariance,
        substitute_for=sub_for,
        planned_purchase_days=purchase_days,
        min_purchase_amount=context.min_purchase_amount,
        amount_step=context.amount_step,
        repair_cash_reserve=context.repair_cash_reserve,
        available_existing_cash=context.available_existing_cash,
        redemption_limits=context.redemption_limits,
        pending_sell_amounts=context.pending_sell_amounts,
        existing_pending_proceeds=context.pending_sale_proceeds,
    )
    execution = execute_monthly_plan(**kwargs)
    execution, policy = review_month(
        execution, context, monthly_returns, kwargs, capital_info, advisory=advisory
    )
    closing_pending = execution.total_net_sell_proceeds + context.pending_sale_proceeds
    residual = total_wealth - (
        sum(f.executable_holding for f in execution.funds.values())
        + execution.risk_free_after
        + execution.cash_after
        + closing_pending
        + execution.transaction_fees
    )
    if abs(residual) > 1e-6:
        raise RuntimeError("monthly closing balance does not reconcile")
    diagnostics = {
        **execution.allocation_diagnostics,
        **policy,
        "purchase_dates": [str(d) for d in context.planned_purchase_dates],
        "planned_purchase_days": purchase_days,
        "planning_period_days": context.planning_period_days,
        "schedule_status": "user_supplied_dates_require_channel_confirmation"
        if context.planned_purchase_dates
        else "estimated_trading_days_no_calendar",
        "constraint_residuals": {
            **execution.allocation_diagnostics["constraint_residuals"],
            "accounting_error": residual,
        },
    }
    return replace(
        execution,
        accounting_error=residual,
        allocation_diagnostics=diagnostics,
        reserve_repair_pending_proceeds=policy["pending_reserve_proceeds"],
        pending_sale_proceeds=closing_pending,
    )


def is_inert_asset(
    code: str,
    *,
    holdings: Mapping[str, float],
    weights: Mapping[str, float],
    exit_set: set[str],
    unverified_subs: set[str],
    pending_sell_amounts: Mapping[str, float],
    redemption_limits: Mapping[str, float],
) -> bool:
    h = float(holdings.get(code, 0.0))
    if code in exit_set:
        sellable = max(
            0.0,
            min(
                h - float(pending_sell_amounts.get(code, 0.0)),
                float(redemption_limits.get(code, h)),
            ),
        )
        h = max(0.0, h - sellable)
    return (
        h <= EXECUTION_EPSILON
        and float(weights.get(code, 0.0)) <= EXECUTION_EPSILON
        and (code in exit_set or code in unverified_subs)
    )


def decide(decision_input: DecisionInput) -> DecisionResult:
    snapshot = decision_input.market_snapshot
    if future := sorted(
        c
        for c, ts in snapshot.available_at.items()
        if pd.Timestamp(ts) > decision_input.as_of
    ):
        raise ValueError(
            "market data is not available as of decision time: " + ", ".join(future)
        )

    ctx = decision_input.execution_context
    extra_warnings: list[str] = []
    if not ctx.carry_confirmed and ctx.carry_cash:
        extra_warnings.append("carry_unconfirmed")
    exit_set = {str(c) for c in ctx.exit_fund_codes}
    holdings_map, weights_map = (
        decision_input.portfolio_state.holdings,
        decision_input.strategy_spec.target_weights,
    )
    unverified_subs = {
        sub
        for g in ctx.substitution_groups
        for sub in g.substitutes
        if not asset_return_verified(snapshot.return_quality, g.primary_fund)
        or not asset_return_verified(snapshot.return_quality, sub)
    }
    if unverified_subs:
        ctx = replace(
            ctx,
            investment_limits={
                **ctx.investment_limits,
                **{
                    s: {"monthly_limit": 0.0, "limit_basis": "gross_cash_out"}
                    for s in unverified_subs
                },
            },
        )
    if unverified_subs - exit_set:
        extra_warnings.append("substitute_receiving_disabled_unverified_returns")

    def is_inert(code: str) -> bool:
        return is_inert_asset(
            code,
            holdings=holdings_map,
            weights=weights_map,
            exit_set=exit_set,
            unverified_subs=unverified_subs,
            pending_sell_amounts=ctx.pending_sell_amounts,
            redemption_limits=ctx.redemption_limits,
        )

    if ctx.execution_covariance is not None:
        cov_df = ctx.execution_covariance
        cov_codes = [str(c) for c in cov_df.columns]
        active_risky = [
            str(c)
            for c in snapshot.price_series
            if str(c) != "RiskFree" and not is_inert(str(c))
        ]
        unverified_cov = [
            c
            for c in cov_codes
            if not asset_return_verified(snapshot.return_quality, c)
        ]
        if any(
            not asset_return_verified(snapshot.return_quality, c) for c in active_risky
        ) or any(not is_inert(c) for c in unverified_cov):
            ctx = replace(ctx, execution_covariance=None)
            if (
                ctx.substitution_groups
                and "substitute_receiving_disabled_unverified_returns"
                not in extra_warnings
            ):
                extra_warnings.append(
                    "substitute_receiving_disabled_unverified_returns"
                )
        elif unverified_cov:
            verified_cols = [c for c in cov_codes if c not in set(unverified_cov)]
            ctx = replace(
                ctx,
                execution_covariance=cov_df.loc[verified_cols, verified_cols]
                if verified_cols
                else None,
            )

    execution = plan_month(
        columns=list(snapshot.price_series),
        state=decision_input.portfolio_state,
        strategy=decision_input.strategy_spec,
        context=ctx,
        as_of=decision_input.as_of,
        monthly_returns=snapshot_returns(snapshot, decision_input.as_of),
    )
    quality_ok = all(
        asset_return_verified(snapshot.return_quality, c)
        for c in required_return_quality(
            snapshot.return_quality, exit_set, holdings_map, weights_map
        )
    )
    return DecisionResult(
        strategy_policy_id=decision_input.strategy_spec.policy_id,
        strategy_spec_hash=canonical_hash(decision_input.strategy_spec),
        market_snapshot_hash=snapshot.data_hash,
        portfolio_state_hash=canonical_hash(decision_input.portfolio_state),
        decision_engine_version=DECISION_ENGINE_VERSION,
        solver_version=str(
            execution.allocation_diagnostics.get("solver", "deterministic-waterfill-v2")
        ),
        signal_cutoff=max(snapshot.available_at.values()),
        target_allocation={c: f.target_holding for c, f in execution.funds.items()},
        execution_plan=execution,
        constraint_residuals={
            "cash_reserve_shortfall": execution.cash_reserve_shortfall,
            "accounting_error": float(execution.accounting_error),
            "aggregate_net_gap_respected": bool(
                execution.allocation_diagnostics.get("constraint_residuals", {}).get(
                    "feasible", False
                )
            ),
        },
        warnings=(
            *(() if quality_ok else ("return_data_quality_requires_research_mode",)),
            *extra_warnings,
        ),
        decision_readiness="manual_review_required" if quality_ok else "research_only",
    )
