"""Asset diagnostics at the saved cutoff with an optional public subscription quote."""

import math
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
from threading import BoundedSemaphore
from typing import Annotated, Literal

import akshare as ak
import pandas as pd
from pydantic import Field, field_validator, model_validator

from agent.read_tools import checked_tool, saved_plan
from agent.tools import ToolOutcome, tool_failure
from agent.workbench_context import Code, StrictModel
from core.domain import NO_OBSERVATIONS_AT_CUTOFF
from core.risk import calculate_nav_max_drawdown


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
        if not isinstance(value, list) or any(
            type(month) is not int for month in value
        ):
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
            for field, column in (("purchase", "申购状态"), ("redemption", "赎回状态")):
                if pd.notna(row.get(column)):
                    result[field] = str(row[column])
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
    snapshot = plan.decision_input.market_snapshot
    item = snapshot.total_return_series.get(code)
    if item is None:
        return None, snapshot.source, "no_saved_series"
    if snapshot.source == item.source == "akshare:eastmoney":
        # Earlier production archives include carried-forward values on peer quote dates.
        return None, item.source, "observation_dates_unverified"
    quality = snapshot.return_quality[code]
    if NO_OBSERVATIONS_AT_CUTOFF in quality.warnings:
        return None, item.source, NO_OBSERVATIONS_AT_CUTOFF
    if (
        quality.status not in {"verified", "reconciled"}
        or not quality.corporate_action_coverage_complete
    ):
        return None, item.source, "unverified_returns"
    if code == "RiskFree" and item.source in {
        "akshare:eastmoney",
        "caller-supplied",
        "missing-risk-free-placeholder",
    }:
        return None, item.source, "observed_risk_free_series_unavailable"
    series = item.values.copy()
    cutoff = plan.decision_input.as_of
    if series.index.tz is None and cutoff.tz is not None:
        cutoff = cutoff.tz_convert("Asia/Shanghai").tz_localize(None)
    elif series.index.tz is not None and cutoff.tz is None:
        cutoff = cutoff.tz_localize(series.index.tz)
    series = series.loc[series.index <= cutoff]
    if series.empty:
        return None, item.source, "no_observations_at_cutoff"
    if series.index.tz is not None:
        series.index = series.index.tz_localize(None)
    series.index = series.index.normalize()
    return series, item.source, None


def _daily_returns(series):
    """Use adjacent observed days or Friday–Monday closes, skipping unknown gaps."""
    starts, ends = series.index[:-1], series.index[1:]
    days = (ends - starts).days
    adjacent = (days == 1) | ((days == 3) & (starts.weekday == 4) & (ends.weekday == 0))
    returns = pd.Series(
        series.pct_change(fill_method=None).iloc[1:].to_numpy(),
        index=pd.MultiIndex.from_arrays([starts, ends]),
    )
    return returns[adjacent]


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
    returns = _daily_returns(values)
    if len(returns) < 2:
        return None, "insufficient_daily_observations"
    if metric == "volatility":
        return float(returns.std(ddof=1) * math.sqrt(252)), None
    if peer is None or peer.loc[:start].empty:
        return None, "insufficient_comparison_history"
    aligned = pd.concat(
        [returns, _daily_returns(peer.loc[:end])], axis=1, join="inner"
    ).dropna()
    if len(aligned) < 2:
        return None, "insufficient_joint_observations"
    if (aligned.nunique() < 2).any():
        return None, "constant_returns"
    correlation = aligned.iloc[:, 0].corr(aligned.iloc[:, 1])
    return (
        (float(correlation), None)
        if pd.notna(correlation)
        else (None, "constant_returns")
    )


def _inspect(context, args):
    assets = {asset.code: asset for asset in context.assets}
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
    metrics = []
    cutoff = (
        plan.decision_input.as_of.date().isoformat()
        if plan
        and reason not in {"observation_dates_unverified", NO_OBSERVATIONS_AT_CUTOFF}
        else None
    )
    for months in args.windows_months:
        for metric in args.metrics:
            error = reason or (peer_reason if metric == "correlation" else None)
            end = values.index[-1] if values is not None else None
            value = None
            if not error:
                value, error = _window_metric(
                    metric, values, peer, end - pd.DateOffset(months=months), end
                )
            metrics.append(
                {
                    "metric": metric,
                    "window_months": months,
                    "value": value,
                    "source": source,
                    "as_of": end.date().isoformat() if end is not None else cutoff,
                    "status": "unavailable" if error else "available",
                    "reason": error,
                }
            )
    asset = assets[args.code]
    saved = (
        plan.decision_input
        if plan and args.code in plan.decision_input.market_snapshot.price_series
        else None
    )
    config = saved.execution_context if saved else None
    data = {
        **asset.model_dump(),
        "buy_fee_rate": config.buy_fees.get(args.code, 0.0) if config else None,
        "sell_fee_rate": config.sell_fees.get(args.code, 0.0) if config else None,
        "investment_limit": config.investment_limits.get(args.code) if config else None,
        "data_quality": (
            {
                "status": saved.market_snapshot.return_quality[args.code].status,
                "source": source,
                "as_of": saved.as_of.isoformat(),
                "plan_status": context.plan.status,
            }
            if saved
            else None
        ),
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
