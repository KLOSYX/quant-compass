"""Verify and replay a recorded decision without accessing live market data."""

import json
import math
from dataclasses import dataclass, fields, replace
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

import pandas as pd

from core.audit_store import AuditUnavailable, ReplayMetadata, read_audit_decision
from core.decision import (
    DECISION_ENGINE_VERSION,
    DecisionInput,
    DecisionResult,
    ExecutionContext,
    PortfolioState,
    StrategySpec,
    decide,
)
from core.domain import (
    AssetPriceSeries,
    AssetTotalReturnSeries,
    CorporateAction,
    MarketSnapshot,
    ReturnQuality,
    SubstitutionGroup,
    canonical_hash,
)


class ReplayError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ReplayedDecision:
    decision_hash: str
    decision_input: DecisionInput
    result: DecisionResult
    metadata: ReplayMetadata


def _invalid():
    raise ValueError("Invalid audit value")


def _pairs(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        _invalid()
    return values


def _load(raw):
    return json.loads(
        raw, object_pairs_hook=_pairs, parse_constant=lambda _: _invalid()
    )


def _object(raw, shape=None):
    if type(raw) is not dict:
        _invalid()
    if shape is not None:
        names = (
            shape if isinstance(shape, set) else {field.name for field in fields(shape)}
        )
        if raw.keys() != names:
            _invalid()
    return raw


def _list(raw):
    if type(raw) is not list:
        _invalid()
    return raw


def _string(raw):
    if type(raw) is not str:
        _invalid()
    return raw


def _bool(raw):
    if type(raw) is not bool:
        _invalid()
    return raw


def _number(raw, *, minimum=None, maximum=None):
    if (
        type(raw) not in (int, float)
        or not math.isfinite(raw)
        or (minimum is not None and raw < minimum)
        or (maximum is not None and raw > maximum)
    ):
        _invalid()
    return raw


def _days(raw):
    if type(raw) is not int or raw < 1:
        _invalid()
    return raw


def _optional(raw, parse):
    return None if raw is None else parse(raw)


def _timestamp(raw):
    value = pd.Timestamp(_string(raw))
    if pd.isna(value) or value.isoformat() != raw:
        _invalid()
    return value


def _date(raw):
    value = _timestamp(raw)
    if value.tz is not None or value != value.normalize():
        _invalid()
    return value.date()


def _string_tuple(raw, *, unique=False):
    items = tuple(_string(item) for item in _list(raw))
    if unique and len(set(items)) != len(items):
        _invalid()
    return items


def _ordered(raw, order, parse):
    obj = _object(raw)
    if set(order) != obj.keys():
        _invalid()
    return {code: parse(obj[code]) for code in order}


def _number_map(raw, *, maximum=None):
    return {
        key: _number(value, minimum=0, maximum=maximum)
        for key, value in _object(raw).items()
    }


@lru_cache(maxsize=16)
def _observed_zone(iso_stamps):
    # V1 stores ISO offsets, not the zone name. A pandas DatetimeIndex needs a
    # single zone. Accept it only if every original instant and local time agree.
    stamps = tuple(_timestamp(value) for value in iso_stamps)
    utc = pd.DatetimeIndex([stamp.tz_convert("UTC") for stamp in stamps])
    local = pd.DatetimeIndex([stamp.tz_localize(None) for stamp in stamps])
    for name in sorted(available_timezones()):
        zone = ZoneInfo(name)
        if (utc.tz_convert(zone).tz_localize(None) == local).all():
            return zone
    raise ReplayError(
        "REPLAY_UNAVAILABLE", "The recorded time offsets could not be restored."
    )


def _series(raw):
    obj = _object(raw, {"index", "values", "name"})
    stamps = tuple(_timestamp(item) for item in _list(obj["index"]))
    offsets = {stamp.utcoffset() for stamp in stamps}
    if len(offsets) > 1:
        if None in offsets:
            _invalid()
        zone = _observed_zone(tuple(obj["index"]))
        index = pd.DatetimeIndex([stamp.tz_convert(zone) for stamp in stamps])
    else:
        index = pd.DatetimeIndex(stamps)
    if index.has_duplicates or not index.is_monotonic_increasing:
        _invalid()
    values = [_number(item, minimum=0) for item in _list(obj["values"])]
    name = obj["name"]
    if name is not None and type(name) not in (str, int, float, bool):
        _invalid()
    return pd.Series(values, index=index, name=name, dtype=float)


def _price(raw):
    obj = _object(raw, AssetPriceSeries)
    return AssetPriceSeries(
        asset_code=_string(obj["asset_code"]),
        values=_series(obj["values"]),
        source=_string(obj["source"]),
        observed_at=_timestamp(obj["observed_at"]),
        availability_quality=_string(obj["availability_quality"]),
    )


def _returns(raw):
    obj = _object(raw, AssetTotalReturnSeries)
    return AssetTotalReturnSeries(
        asset_code=_string(obj["asset_code"]),
        values=_series(obj["values"]),
        source=_string(obj["source"]),
        return_policy=_string(obj["return_policy"]),
    )


def _quality(raw):
    obj = dict(_object(raw, ReturnQuality))
    for key in ("warnings", "reconciliation_precision_basis"):
        obj[key] = _string_tuple(obj[key])
    for key in ("reconciliation_error", "reconciliation_tolerance"):
        obj[key] = _optional(obj[key], _number)
    obj["reconciliation_error_unit"] = _optional(
        obj["reconciliation_error_unit"], _string
    )
    obj["corporate_action_coverage_complete"] = _bool(
        obj["corporate_action_coverage_complete"]
    )
    return ReturnQuality(**obj)


def _action(raw):
    obj = dict(_object(raw, CorporateAction))
    for key in (
        "record_date",
        "ex_date",
        "payment_date",
        "confirmation_date",
        "observed_at",
    ):
        obj[key] = _optional(obj[key], _timestamp)
    for key in ("asset_code", "source", "kind"):
        _string(obj[key])
    for key in ("cash_per_share", "split_ratio"):
        _number(obj[key], minimum=0)
    return CorporateAction(**obj)


def _market(raw, order):
    obj = _object(raw, MarketSnapshot)
    prices = _ordered(obj["price_series"], order, _price)
    returns = _ordered(obj["total_return_series"], order, _returns)
    if any(
        prices[code].asset_code != code or returns[code].asset_code != code
        for code in order
    ):
        _invalid()
    snapshot = MarketSnapshot(
        price_series=prices,
        total_return_series=returns,
        corporate_actions=tuple(
            _action(item) for item in _list(obj["corporate_actions"])
        ),
        return_quality=_ordered(obj["return_quality"], order, _quality),
        fetched_at=_timestamp(obj["fetched_at"]),
        available_at=_ordered(obj["available_at"], order, _timestamp),
        source=_string(obj["source"]),
    )
    if snapshot.data_hash != obj["data_hash"]:
        _invalid()
    return snapshot


def _covariance(raw, market_order):
    obj = _object(raw, {"index", "columns", "values"})
    columns = _string_tuple(obj["columns"], unique=True)
    if (
        not columns
        or columns != _string_tuple(obj["index"], unique=True)
        or not set(columns) <= set(market_order) - {"RiskFree"}
    ):
        _invalid()
    rows = [[_number(item) for item in _list(row)] for row in _list(obj["values"])]
    if len(rows) != len(columns) or any(len(row) != len(columns) for row in rows):
        _invalid()
    return pd.DataFrame(rows, index=columns, columns=columns, dtype=float)


_UNLIMITED = {
    "daily_limit": None,
    "monthly_limit": None,
    "daily_used": 0.0,
    "monthly_used": 0.0,
    "limit_basis": "gross_cash_out",
}


def _limit(raw):
    obj = _object(raw, set(_UNLIMITED))
    for key in ("daily_limit", "monthly_limit"):
        if obj[key] is not None:
            _number(obj[key], minimum=0)
    for key in ("daily_used", "monthly_used"):
        _number(obj[key], minimum=0)
    if obj["limit_basis"] not in ("gross_cash_out", "net_asset_add"):
        _invalid()
    return obj


def _group(raw):
    obj = _object(raw, SubstitutionGroup)
    amount = obj["target_amount"]
    return SubstitutionGroup(
        group_id=_string(obj["group_id"]),
        primary_fund=_string(obj["primary_fund"]),
        substitutes=_string_tuple(obj["substitutes"], unique=True),
        target_amount=None if amount is None else _number(amount, minimum=0),
    )


def _execution_context(raw, market_order):
    raw = dict(_object(raw))
    # Older records remain readable with their original holdings and trades.
    raw.setdefault(
        "rebalance_trim_mode", raw.get("group_rebalance_trim_mode", "to_band")
    )
    for key, default in (
        ("carry_cash", 0.0),
        ("carry_confirmed", False),
        ("pending_reserve_proceeds", raw.get("pending_sale_proceeds", 0.0)),
        ("estimation_window", 36),
        ("risk_free_rate", None),
    ):
        raw.setdefault(key, default)
    obj = dict(_object(raw, ExecutionContext))
    for key in (
        "monthly_budget",
        "minimum_cash_reserve",
        "min_purchase_amount",
        "available_existing_cash",
        "pending_sale_proceeds",
        "pending_reserve_proceeds",
        "carry_cash",
    ):
        _number(obj[key], minimum=0)
    if _number(obj["amount_step"], minimum=0) == 0:
        _invalid()
    _number(obj["rebalance_band"], minimum=0, maximum=1)
    for key in (
        "allow_sales",
        "repair_cash_reserve",
        "reuse_settled_sale_proceeds",
        "rebalance_enabled",
        "carry_confirmed",
    ):
        _bool(obj[key])
    _string(obj["allocation_method"])
    if obj["rebalance_trim_mode"] not in ("to_target", "to_band") or obj[
        "group_rebalance_trim_mode"
    ] not in (None, "to_target", "to_band"):
        _invalid()
    for key in ("buy_fees", "sell_fees", "redemption_limits", "pending_sell_amounts"):
        obj[key] = _number_map(obj[key])
    obj["investment_limits"] = {
        code: _limit(value) for code, value in _object(obj["investment_limits"]).items()
    }
    obj["substitution_groups"] = tuple(
        _group(item) for item in _list(obj["substitution_groups"])
    )
    obj["exit_fund_codes"] = _string_tuple(obj["exit_fund_codes"])
    obj["planning_period_days"] = _days(obj["planning_period_days"])
    obj["planned_purchase_days"] = _optional(obj["planned_purchase_days"], _days)
    obj["business_date"] = _optional(obj["business_date"], _date)
    obj["planned_purchase_dates"] = tuple(
        _date(item) for item in _list(obj["planned_purchase_dates"])
    )
    obj["execution_covariance"] = _optional(
        obj["execution_covariance"], lambda cov: _covariance(cov, market_order)
    )
    return ExecutionContext(**obj)


def _metadata(raw):
    obj = _load(raw) if raw is not None else None
    if (
        not isinstance(obj, dict)
        or type(obj.get("version")) is not int
        or obj["version"] != 1
    ):
        raise ReplayError(
            "REPLAY_UNAVAILABLE", "Regenerate the recommendation to enable replay."
        )
    _object(obj, ReplayMetadata)
    order = _string_tuple(obj["market_asset_order"], unique=True)
    fund_codes = _string_tuple(obj["unique_fund_codes"], unique=True)
    project_risk_free = _bool(obj["project_risk_free"])
    if (
        not order
        or set(fund_codes) != set(order) - {"RiskFree"}
        or (project_risk_free and "RiskFree" not in order)
    ):
        _invalid()
    return ReplayMetadata(
        order,
        _string_tuple(obj["holding_order"], unique=True),
        fund_codes,
        project_risk_free,
    )


def _decision_input(raw, metadata):
    obj = _object(raw, DecisionInput)
    state = _object(obj["portfolio_state"], PortfolioState)
    strategy = _object(obj["strategy_spec"], StrategySpec)
    order = metadata.market_asset_order
    return DecisionInput(
        as_of=_timestamp(obj["as_of"]),
        portfolio_state=PortfolioState(
            holdings=_ordered(
                state["holdings"],
                metadata.holding_order,
                lambda value: _number(value, minimum=0),
            ),
            cash=_number(state["cash"], minimum=0),
        ),
        market_snapshot=_market(obj["market_snapshot"], order),
        strategy_spec=StrategySpec(
            policy_id=_string(strategy["policy_id"]),
            target_weights=_number_map(strategy["target_weights"], maximum=1),
        ),
        execution_context=_execution_context(obj["execution_context"], order),
    )


def replay_decision(
    decision_hash: str, *, path: Path | None = None
) -> ReplayedDecision:
    try:
        row = read_audit_decision(decision_hash, path=path)
    except AuditUnavailable as exc:
        raise ReplayError(
            "AUDIT_UNAVAILABLE", "The audit ledger is unavailable."
        ) from exc
    if row is None:
        raise ReplayError(
            "REPLAY_UNAVAILABLE", "The recorded recommendation is unavailable."
        )
    try:
        metadata = _metadata(row.replay_json)
        raw_input = _load(row.input_json)
        raw_result = _object(_load(row.result_json), DecisionResult)
        if canonical_hash({"input": raw_input, "result": raw_result}) != decision_hash:
            _invalid()
        if raw_result["decision_engine_version"] != DECISION_ENGINE_VERSION:
            raise ReplayError(
                "REPLAY_UNAVAILABLE",
                "Regenerate the recommendation with the current decision engine.",
            )
        decision_input = _decision_input(raw_input, metadata)
        if (
            row.strategy_policy_id != decision_input.strategy_spec.policy_id
            or canonical_hash(decision_input) != canonical_hash(raw_input)
        ):
            _invalid()
        if row.snapshot_json is None:
            raise ReplayError(
                "REPLAY_UNAVAILABLE", "The recorded market snapshot is unavailable."
            )
        if canonical_hash(decision_input.market_snapshot) != canonical_hash(
            _load(row.snapshot_json)
        ):
            _invalid()
        result = decide(decision_input)
        if canonical_hash(result) != canonical_hash(raw_result):
            _invalid()
        return ReplayedDecision(decision_hash, decision_input, result, metadata)
    except ReplayError:
        raise
    except (ValueError, TypeError, ArithmeticError, KeyError, RuntimeError) as exc:
        raise ReplayError(
            "REPLAY_MISMATCH", "The original recommendation could not be reproduced."
        ) from exc


def recorded_decision(row) -> ReplayedDecision:
    """Read a saved result for display, including ledgers predating replay metadata."""
    from core.execution import ExecutionResult, FundExecution

    try:
        raw = _object(_load(row.input_json), DecisionInput)
        result = dict(_object(_load(row.result_json), DecisionResult))
        if canonical_hash({"input": raw, "result": result}) != row.decision_hash:
            _invalid()
        execution = dict(_object(result["execution_plan"], ExecutionResult))
        funds = execution["funds"]
        try:
            metadata = _metadata(row.replay_json)
        except ReplayError:
            # Canonical display order suffices for reading already recorded trades.
            codes = tuple(raw["market_snapshot"]["price_series"])
            metadata = ReplayMetadata(
                codes,
                tuple(raw["portfolio_state"]["holdings"]),
                tuple(funds),
                "RiskFree" in codes,
            )
        saved_input = _decision_input(raw, metadata)
        execution["funds"] = {
            k: FundExecution(**_object(v, FundExecution)) for k, v in funds.items()
        }
        result["execution_plan"] = ExecutionResult(**execution)
        result["signal_cutoff"] = _timestamp(result["signal_cutoff"])
        result["warnings"] = _string_tuple(result["warnings"])
        return ReplayedDecision(
            row.decision_hash, saved_input, DecisionResult(**result), metadata
        )
    except (KeyError, TypeError, ArithmeticError, ValueError) as exc:
        raise ReplayError(
            "AUDIT_UNAVAILABLE", "The recorded result could not be read."
        ) from exc


def apply_overrides(base: DecisionInput, overrides: dict) -> DecisionInput:
    """Apply structurally validated scenario inputs to distinct account/context objects."""
    context = base.execution_context
    changes = dict(overrides)
    if "rebalance_trim_mode" in changes:
        changes["group_rebalance_trim_mode"] = None
    cash = changes.pop("current_cash", base.portfolio_state.cash)
    if "monthly_budget_delta" in changes:
        changes["monthly_budget"] = context.monthly_budget + changes.pop(
            "monthly_budget_delta"
        )
    budget = changes.get("monthly_budget", context.monthly_budget)
    if not math.isfinite(budget) or budget < 0:
        raise ReplayError(
            "INVALID_INPUT", "The scenario budget must be finite and nonnegative."
        )
    if changes.get("available_existing_cash", context.available_existing_cash) > cash:
        raise ReplayError(
            "INVALID_INPUT", "Available existing cash exceeds scenario cash."
        )
    if "planned_purchase_days" in changes and (
        context.planned_purchase_dates
        or changes["planned_purchase_days"] > context.planning_period_days
    ):
        raise ReplayError(
            "INVALID_INPUT", "Purchase days conflict with the saved schedule."
        )
    edits = changes.pop("investment_limits", ())
    if edits:
        limits = dict(context.investment_limits)
        for edit in edits:
            code = edit["code"]
            if code not in base.market_snapshot.price_series or code in {
                "Cash",
                "PendingCash",
            }:
                raise ReplayError(
                    "INVALID_INPUT",
                    "A limit override refers to an asset outside the plan.",
                )
            limits[code] = {
                **limits.get(code, _UNLIMITED),
                **{key: value for key, value in edit.items() if key != "code"},
            }
        changes["investment_limits"] = limits
    return replace(
        base,
        portfolio_state=replace(base.portfolio_state, cash=cash),
        execution_context=replace(context, **changes),
    )
