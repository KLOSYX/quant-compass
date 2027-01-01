"""What-if simulation, asset diagnostics inspection, and unified workbench tool registry."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
import math
from threading import BoundedSemaphore
from typing import Annotated, Literal

import akshare as ak
import pandas as pd
from pydantic import Field, ValidationError, field_validator, model_validator

from agent.tools import (
    DIAGNOSTICS_TOOL,
    HISTORY_TOOL,
    RECONCILIATION_TOOL,
    SNAPSHOT_TOOL,
    LocalTool,
    ToolOutcome,
    checked_tool,
    json_schema_for,
    saved_plan,
    tool_failure,
)
from agent.workbench_context import Code, Money, StrictModel, WorkbenchContext
from core.audit import ReplayError, apply_overrides, replay_decision
from core.decision import decide
from core.domain import ASSET_CATEGORIES, NO_OBSERVATIONS_AT_CUTOFF
from core.portfolio_diagnostics import (
    adjacent_daily_returns,
    verified_total_return_series,
)
from core.recommendation_summary import recommendation_delta, summarize_recommendation
from core.risk import calculate_nav_max_drawdown


class LimitOverride(StrictModel):
    code: Code
    daily_limit: Money | None = None
    monthly_limit: Money | None = None

    @model_validator(mode="after")
    def require_limit(self):
        if not self.model_fields_set - {"code"}:
            raise ValueError("Specify at least one limit")
        return self


class Overrides(StrictModel):
    monthly_budget: Money | None = None
    monthly_budget_delta: float | None = None
    current_cash: Money | None = None
    available_existing_cash: Money | None = None
    minimum_cash_reserve: Money | None = None
    rebalance_enabled: bool | None = None
    rebalance_trim_mode: Literal["to_band", "to_target"] | None = None
    rebalance_band: Annotated[float, Field(ge=0, le=1)] | None = None
    planned_purchase_days: Annotated[int, Field(ge=1)] | None = None
    investment_limits: (
        Annotated[list[LimitOverride], Field(min_length=1, max_length=32)] | None
    ) = None

    @model_validator(mode="after")
    def validate_changes(self):
        keys = self.model_fields_set
        if not keys or any(getattr(self, k) is None for k in keys):
            raise ValueError("Specify non-null overrides")
        if {"monthly_budget", "monthly_budget_delta"} <= keys:
            raise ValueError("The two budget overrides are mutually exclusive")
        codes = [it.code for it in self.investment_limits or ()]
        if len(set(codes)) != len(codes):
            raise ValueError("Duplicate limit override")
        return self


class WhatIfArgs(StrictModel):
    overrides: Overrides


WHAT_IF_PARAMETERS = json_schema_for(
    WhatIfArgs, keep_null_fields={"daily_limit", "monthly_limit"}
)


def _model_totals(summary: dict) -> dict:
    return {
        "rebalancing": summary["rebalancing"],
        **{
            k: summary["cash"][k]
            for k in (
                "monthly_budget",
                "gross_buy",
                "cash_after",
                "cash_reserve_shortfall",
            )
        },
        "transaction_fees": summary["fees"]["transaction_fees"],
        "pending_after": summary["settlement"]["pending_after"],
        "target_reached": summary["deviations"]["target_reached"],
        "group_target_reached": summary["deviations"]["group_target_reached"],
        **{
            k: summary[k]
            for k in (
                "constraint_residuals",
                "decision_readiness",
                "allocation_status",
                "fallback_used",
            )
        },
    }


def simulate_what_if(context: WorkbenchContext, arguments: object) -> ToolOutcome:
    try:
        parsed = WhatIfArgs.model_validate(arguments)
    except ValidationError:
        return tool_failure("INVALID_INPUT", "Invalid what-if assumptions.")
    if context.plan.status == "missing":
        return tool_failure(
            "PLAN_REQUIRED",
            "Generate a recommendation in the workbench.",
            unavailable=True,
        )
    if context.plan.status == "stale":
        return tool_failure(
            "PLAN_STALE",
            "Refresh the recommendation to run a what-if.",
            unavailable=True,
        )
    if context.confirmed_target_weights is None:
        return tool_failure(
            "TARGET_MISMATCH", "The saved plan requires an explicitly confirmed target."
        )
    try:
        base = replay_decision(context.plan.decision_hash)
        if (
            base.decision_input.strategy_spec.target_weights
            != context.confirmed_target_weights
        ):
            return tool_failure(
                "TARGET_MISMATCH",
                "The confirmed target differs from the saved recommendation.",
            )
        pool = {a.code for a in context.assets}
        if pool - {"RiskFree"} != set(base.metadata.unique_fund_codes) or (
            ("RiskFree" in pool) != base.metadata.project_risk_free
        ):
            return tool_failure(
                "PLAN_STALE",
                "The current asset pool differs from the saved recommendation.",
            )
        overrides = parsed.overrides.model_dump(exclude_unset=True)
        if any(it["code"] not in pool for it in overrides.get("investment_limits", ())):
            return tool_failure(
                "INVALID_INPUT", "A limit override refers to an asset outside the plan."
            )
        scenario_input = apply_overrides(base.decision_input, overrides)
        edited = decide(scenario_input)
    except ReplayError as exc:
        return tool_failure(
            exc.code,
            str(exc),
            unavailable=exc.code in {"REPLAY_UNAVAILABLE", "AUDIT_UNAVAILABLE"},
            retryable=exc.code == "AUDIT_UNAVAILABLE",
        )
    except ValueError:
        return tool_failure(
            "INVALID_INPUT", "The assumptions are outside the saved execution policy."
        )

    submitted = context.plan.meta.assets if context.plan.meta is not None else []
    opts = dict(
        unique_fund_codes=base.metadata.unique_fund_codes,
        project_risk_free=base.metadata.project_risk_free,
        asset_categories={
            a.code: a.category for a in submitted if a.category in ASSET_CATEGORIES
        },
    )
    baseline, scenario = (
        summarize_recommendation(base.decision_input, base.result, **opts),
        summarize_recommendation(scenario_input, edited, **opts),
    )
    b_proj, s_proj, delta = (
        baseline.scenario_projection(),
        scenario.scenario_projection(),
        recommendation_delta(baseline, scenario),
    )
    data = {
        "kind": "simulation",
        "base_decision_hash": base.decision_hash,
        "as_of": base.decision_input.as_of.isoformat(),
        "market_snapshot_hash": base.result.market_snapshot_hash,
        "assumptions": overrides,
        "baseline": b_proj,
        "scenario": s_proj,
        "delta": delta,
        "risk_status": "not_recomputed",
        "projected_account_risk": None,
    }
    selected = sorted(
        (r for r in delta["rows"] if r["code"] not in {"Cash", "PendingCash"}),
        key=lambda r: (
            -max(abs(r["gross_buy"]), abs(r["gross_sell"]), abs(r["target_deviation"]))
        ),
    )
    model = {
        "kind": "simulation",
        "as_of": data["as_of"],
        "assumptions": overrides,
        "risk_status": "not_recomputed",
        "baseline": _model_totals(b_proj),
        "scenario": _model_totals(s_proj),
        "row_count": len(selected),
        "omitted_count": max(0, len(selected) - 10),
        "row_changes": selected[:10],
    }
    return ToolOutcome("ok", data=data, model_data=model)


SIMULATION_TOOL = LocalTool(
    name="simulate_what_if",
    description="Compare an explicitly confirmed current recommendation and a local simulation at the same market cutoff. Changes are hypothetical and are never saved.",
    parameters=WHAT_IF_PARAMETERS,
    execute=simulate_what_if,
)


Metric = Literal["return", "drawdown", "volatility", "correlation"]


class AssetArgs(StrictModel):
    code: Code
    metrics: Annotated[list[Metric], Field(min_length=1, max_length=4)] = [
        "return",
        "drawdown",
        "volatility",
    ]
    windows_months: Annotated[
        list[Literal[1, 3, 6, 12]], Field(min_length=1, max_length=4)
    ] = [1, 3, 6, 12]
    compare_code: Code | None = None
    include_public_status: bool = False

    @field_validator("windows_months", mode="before")
    @classmethod
    def require_integer_windows(cls, value):
        if not isinstance(value, list) or any(type(m) is not int for m in value):
            raise ValueError("Choose integer windows")
        return value

    @model_validator(mode="after")
    def check_options(self):
        if len(set(self.metrics)) != len(self.metrics) or len(
            set(self.windows_months)
        ) != len(self.windows_months):
            raise ValueError("Duplicates are not supported")
        if self.code in {"Cash", "PendingCash"} or self.compare_code in {
            "Cash",
            "PendingCash",
        }:
            raise ValueError("Choose a portfolio asset")
        if "correlation" in self.metrics:
            if not self.compare_code or self.compare_code == self.code:
                raise ValueError("Choose a distinct asset for correlation")
        elif "compare_code" in self.model_fields_set:
            raise ValueError("Comparison is only available for correlation")
        return self


_PUBLIC_IO = ThreadPoolExecutor(max_workers=1, thread_name_prefix="public-fund-status")
_PUBLIC_SLOT = BoundedSemaphore(1)


def public_status(code, requested):
    result = {
        "source": "akshare:fund_purchase_em",
        "as_of": None,
        "status": "not_requested",
        "purchase": None,
        "redemption": None,
        "channel_status": "requires_channel_confirmation",
    }
    if not requested:
        return result
    result["status"] = "unavailable"
    if code == "RiskFree" or not _PUBLIC_SLOT.acquire(blocking=False):
        return result
    future = _PUBLIC_IO.submit(ak.fund_purchase_em)
    future.add_done_callback(lambda _: _PUBLIC_SLOT.release())
    try:
        table = future.result(timeout=3.0)
        matching = table.loc[table["基金代码"].astype(str) == code]
        if len(matching) == 1:
            row = matching.iloc[0]
            for fld, col in (("purchase", "申购状态"), ("redemption", "赎回状态")):
                if pd.notna(row.get(col)):
                    result[fld] = str(row[col])
            if result["purchase"] or result["redemption"]:
                result.update(
                    as_of=datetime.now(timezone.utc).isoformat(), status="available"
                )
    except FutureTimeout:
        result["reason"] = "provider_timeout"
    except Exception:
        result["reason"] = "provider_unavailable"
    return result


def _observations(plan, code):
    if plan is None:
        return None, None, "no_saved_series"
    snap = plan.decision_input.market_snapshot
    item = snap.total_return_series.get(code)
    source = item.source if item is not None else snap.source
    series, reason = verified_total_return_series(plan.decision_input, code)
    return series, source, reason


def _window_metric(metric, observations, peer, start, end):
    prior = observations.loc[:start]
    if prior.empty:
        return None, "insufficient_history"
    values = observations.loc[prior.index[-1] : end]
    if len(values) < 2:
        return None, "insufficient_observations"
    if metric == "return":
        return float(values.iloc[-1] / values.iloc[0] - 1), None
    if metric == "drawdown":
        return float(calculate_nav_max_drawdown(values)), None
    returns = adjacent_daily_returns(values)
    if len(returns) < 2:
        return None, "insufficient_daily_observations"
    if metric == "volatility":
        return float(returns.std(ddof=1) * math.sqrt(252)), None
    if peer is None or peer.loc[:start].empty:
        return None, "insufficient_comparison_history"
    aligned = pd.concat(
        [returns, adjacent_daily_returns(peer.loc[:end])], axis=1, join="inner"
    ).dropna()
    if len(aligned) < 2:
        return None, "insufficient_joint_observations"
    if (aligned.nunique() < 2).any():
        return None, "constant_returns"
    corr = aligned.iloc[:, 0].corr(aligned.iloc[:, 1])
    return (float(corr), None) if pd.notna(corr) else (None, "constant_returns")


def _inspect(context, args):
    assets = {a.code: a for a in context.assets}
    if args.code not in assets or (
        args.compare_code and args.compare_code not in assets
    ):
        return tool_failure("INVALID_INPUT", "Select assets in the current workbench.")
    plan = saved_plan(context) if context.plan.decision_hash else None
    values, source, reason = _observations(plan, args.code)
    peer, _, peer_reason = (
        _observations(plan, args.compare_code)
        if args.compare_code
        else (None, None, None)
    )
    cutoff = (
        plan.decision_input.as_of.date().isoformat()
        if plan
        and reason not in {"observation_dates_unverified", NO_OBSERVATIONS_AT_CUTOFF}
        else None
    )
    metrics = []
    for months in args.windows_months:
        for metric in args.metrics:
            err = reason or (peer_reason if metric == "correlation" else None)
            end = values.index[-1] if values is not None else None
            val = None
            if not err:
                val, err = _window_metric(
                    metric, values, peer, end - pd.DateOffset(months=months), end
                )
            metrics.append(
                {
                    "metric": metric,
                    "window_months": months,
                    "value": val,
                    "source": source,
                    "as_of": end.date().isoformat() if end is not None else cutoff,
                    "status": "unavailable" if err else "available",
                    "reason": err,
                }
            )
    saved = (
        plan.decision_input
        if plan and args.code in plan.decision_input.market_snapshot.price_series
        else None
    )
    cfg = saved.execution_context if saved else None
    data = {
        **assets[args.code].model_dump(),
        "buy_fee_rate": cfg.buy_fees.get(args.code, 0.0) if cfg else None,
        "sell_fee_rate": cfg.sell_fees.get(args.code, 0.0) if cfg else None,
        "investment_limit": cfg.investment_limits.get(args.code) if cfg else None,
        "data_quality": {
            "status": saved.market_snapshot.return_quality[args.code].status,
            "source": source,
            "as_of": saved.as_of.isoformat(),
            "plan_status": context.plan.status,
        }
        if saved
        else None,
        "metrics": metrics,
        "public_status": public_status(args.code, args.include_public_status),
    }
    return ToolOutcome("ok", data, data)


INSPECT_TOOL = checked_tool(
    "inspect_asset",
    "Inspect an approved asset using the recorded total-return series. Public availability is optional.",
    AssetArgs,
    _inspect,
)
WORKBENCH_TOOLS = (
    SNAPSHOT_TOOL,
    RECONCILIATION_TOOL,
    HISTORY_TOOL,
    DIAGNOSTICS_TOOL,
    INSPECT_TOOL,
    SIMULATION_TOOL,
)
