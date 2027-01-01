"""Strict offline decision replay and audit store re-exports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from datetime import date
from functools import lru_cache
import json
import math
from pathlib import Path
import types
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints
from zoneinfo import ZoneInfo, available_timezones

import pandas as pd

from core.audit_store import (
    SCHEMA_VERSION,
    AuditDecision,
    AuditStore,
    AuditUnavailable,
    ReplayMetadata,
    audit_path,
    default_audit_store,
    migrate,
    read_audit_decision,
    read_decision_history,
    read_previous_decision_hash,
)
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

__all__ = [
    "AuditDecision",
    "AuditStore",
    "AuditUnavailable",
    "ReplayError",
    "ReplayMetadata",
    "ReplayedDecision",
    "SCHEMA_VERSION",
    "apply_overrides",
    "audit_path",
    "default_audit_store",
    "migrate",
    "read_audit_decision",
    "read_decision_history",
    "read_previous_decision_hash",
    "recorded_decision",
    "replay_decision",
]

_UNLIMITED = {
    "daily_limit": None,
    "monthly_limit": None,
    "daily_used": 0.0,
    "monthly_used": 0.0,
    "limit_basis": "gross_cash_out",
}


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


def _bad():
    raise ValueError("Invalid audit value")


def _load_strict(raw: str):
    def pairs(ps):
        d = dict(ps)
        return d if len(d) == len(ps) else _bad()

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: _bad())


def _obj(raw, shape=None) -> dict:
    if type(raw) is not dict:
        _bad()
    if shape is not None and raw.keys() != (
        shape if isinstance(shape, set) else {f.name for f in fields(shape)}
    ):
        _bad()
    return raw


def _typed(raw, expected):
    return raw if type(raw) is expected else _bad()


def _num(raw, *, lo=None, hi=None):
    if type(raw) not in (int, float) or not math.isfinite(raw):
        _bad()
    if (lo is not None and raw < lo) or (hi is not None and raw > hi):
        _bad()
    return raw


def _ts(raw) -> pd.Timestamp:
    v = pd.Timestamp(_typed(raw, str))
    return v if not pd.isna(v) and v.isoformat() == raw else _bad()


def _day_date(raw):
    v = _ts(raw)
    return v.date() if v.tz is None and v == v.normalize() else _bad()


def _str_tuple(raw, *, unique=False) -> tuple[str, ...]:
    items = tuple(_typed(x, str) for x in _typed(raw, list))
    return items if not unique or len(set(items)) == len(items) else _bad()


def _ordered(raw, order, parse) -> dict:
    obj = _obj(raw)
    return {k: parse(obj[k]) for k in order} if set(order) == obj.keys() else _bad()


@lru_cache(maxsize=16)
def _observed_zone(iso_stamps):
    stamps = tuple(_ts(v) for v in iso_stamps)
    utc = pd.DatetimeIndex([s.tz_convert("UTC") for s in stamps])
    local = pd.DatetimeIndex([s.tz_localize(None) for s in stamps])
    for name in sorted(available_timezones()):
        zone = ZoneInfo(name)
        if (utc.tz_convert(zone).tz_localize(None) == local).all():
            return zone
    raise ReplayError(
        "REPLAY_UNAVAILABLE", "The recorded time offsets could not be restored."
    )


def _series(raw) -> pd.Series:
    obj = _obj(raw, {"index", "values", "name"})
    stamps = tuple(_ts(x) for x in _typed(obj["index"], list))
    offsets = {s.utcoffset() for s in stamps}
    if len(offsets) > 1:
        if None in offsets:
            _bad()
        zone = _observed_zone(tuple(obj["index"]))
        idx = pd.DatetimeIndex([s.tz_convert(zone) for s in stamps])
    else:
        idx = pd.DatetimeIndex(stamps)
    if idx.has_duplicates or not idx.is_monotonic_increasing:
        _bad()
    vals = [_num(x, lo=0) for x in _typed(obj["values"], list)]
    name = obj["name"]
    if name is not None and type(name) not in (str, int, float, bool):
        _bad()
    return pd.Series(vals, index=idx, name=name, dtype=float)


@lru_cache(maxsize=32)
def _hints(cls):
    return get_type_hints(cls)


def _decode_val(raw, hint):
    origin, args = get_origin(hint), get_args(hint)
    if origin in (Union, types.UnionType):
        if raw is None and type(None) in args:
            return None
        non_none = [a for a in args if a is not type(None)]
        return _decode_val(raw, non_none[0]) if len(non_none) == 1 else _bad()
    if origin is Literal or hint is str:
        return _typed(raw, str)
    if hint is bool:
        return _typed(raw, bool)
    if hint is int:
        return raw if type(raw) is int and raw >= 1 else _bad()
    if hint is float:
        return _num(raw, lo=0)
    if hint is pd.Timestamp:
        return _ts(raw)
    if hint is date:
        return _day_date(raw)
    if hint is pd.Series:
        return _series(raw)
    if origin is tuple and args == (str, ...):
        return _str_tuple(raw)
    if origin is Mapping and args == (str, float):
        return {k: _num(v, lo=0) for k, v in _obj(raw).items()}
    return _bad()


def _decode_dc(raw, cls, overrides: Mapping[str, Any] = ()):
    obj, hints = _obj(raw, cls), _hints(cls)
    return cls(
        **{
            f.name: overrides[f.name](obj[f.name])
            if f.name in overrides
            else _decode_val(obj[f.name], hints[f.name])
            for f in fields(cls)
        }
    )


def _market(raw, order) -> MarketSnapshot:
    obj = _obj(raw, MarketSnapshot)
    prices = _ordered(
        obj["price_series"], order, lambda r: _decode_dc(r, AssetPriceSeries)
    )
    rets = _ordered(
        obj["total_return_series"],
        order,
        lambda r: _decode_dc(r, AssetTotalReturnSeries),
    )
    if any(prices[c].asset_code != c or rets[c].asset_code != c for c in order):
        _bad()

    def _opt_num(v):
        return None if v is None else _num(v)

    q_ov = {"reconciliation_error": _opt_num, "reconciliation_tolerance": _opt_num}
    snap = MarketSnapshot(
        price_series=prices,
        total_return_series=rets,
        corporate_actions=tuple(
            _decode_dc(x, CorporateAction)
            for x in _typed(obj["corporate_actions"], list)
        ),
        return_quality=_ordered(
            obj["return_quality"], order, lambda r: _decode_dc(r, ReturnQuality, q_ov)
        ),
        fetched_at=_ts(obj["fetched_at"]),
        available_at=_ordered(obj["available_at"], order, _ts),
        source=_typed(obj["source"], str),
    )
    if snap.data_hash != obj["data_hash"]:
        _bad()
    return snap


def _execution_context(raw, market_order) -> ExecutionContext:
    raw = dict(_obj(raw))
    raw.setdefault(
        "rebalance_trim_mode", raw.get("group_rebalance_trim_mode", "to_band")
    )
    for k, d in (
        ("carry_cash", 0.0),
        ("carry_confirmed", False),
        ("pending_reserve_proceeds", raw.get("pending_sale_proceeds", 0.0)),
        ("estimation_window", 36),
        ("risk_free_rate", None),
    ):
        raw.setdefault(k, d)

    def parse_lim(r):
        o = _obj(r, set(_UNLIMITED))
        for k in ("daily_limit", "monthly_limit"):
            if o[k] is not None:
                _num(o[k], lo=0)
        for k in ("daily_used", "monthly_used"):
            _num(o[k], lo=0)
        return o if o["limit_basis"] in ("gross_cash_out", "net_asset_add") else _bad()

    def parse_cov(r):
        if r is None:
            return None
        o = _obj(r, {"index", "columns", "values"})
        cols = _str_tuple(o["columns"], unique=True)
        if (
            not cols
            or cols != _str_tuple(o["index"], unique=True)
            or not set(cols) <= set(market_order) - {"RiskFree"}
        ):
            _bad()
        rows = [
            [_num(v) for v in _typed(row, list)] for row in _typed(o["values"], list)
        ]
        if len(rows) != len(cols) or any(len(row) != len(cols) for row in rows):
            _bad()
        return pd.DataFrame(rows, index=cols, columns=cols, dtype=float)

    def mode_ok(v, allow_none=False):
        return (
            v if v in ("to_target", "to_band") or (allow_none and v is None) else _bad()
        )

    return _decode_dc(
        raw,
        ExecutionContext,
        {
            "amount_step": lambda v: v if _num(v, lo=0) > 0 else _bad(),
            "rebalance_band": lambda v: _num(v, lo=0, hi=1),
            "rebalance_trim_mode": mode_ok,
            "group_rebalance_trim_mode": lambda v: mode_ok(v, True),
            "investment_limits": lambda v: {
                c: parse_lim(x) for c, x in _obj(v).items()
            },
            "substitution_groups": lambda v: tuple(
                _decode_dc(
                    x,
                    SubstitutionGroup,
                    {"substitutes": lambda s: _str_tuple(s, unique=True)},
                )
                for x in _typed(v, list)
            ),
            "planned_purchase_dates": lambda v: tuple(
                _day_date(x) for x in _typed(v, list)
            ),
            "execution_covariance": parse_cov,
            "estimation_window": lambda v: v,
            "risk_free_rate": lambda v: v,
        },
    )


def _metadata(raw) -> ReplayMetadata:
    obj = _load_strict(raw) if raw is not None else None
    if (
        not isinstance(obj, dict)
        or type(obj.get("version")) is not int
        or obj["version"] != 1
    ):
        raise ReplayError(
            "REPLAY_UNAVAILABLE", "Regenerate the recommendation to enable replay."
        )
    meta = _decode_dc(
        obj,
        ReplayMetadata,
        {
            k: (lambda v: _str_tuple(v, unique=True))
            for k in ("market_asset_order", "holding_order", "unique_fund_codes")
        },
    )
    if (
        not meta.market_asset_order
        or set(meta.unique_fund_codes) != set(meta.market_asset_order) - {"RiskFree"}
        or (meta.project_risk_free and "RiskFree" not in meta.market_asset_order)
    ):
        _bad()
    return meta


def _decision_input(raw, meta: ReplayMetadata) -> DecisionInput:
    obj = _obj(raw, DecisionInput)
    return DecisionInput(
        as_of=_ts(obj["as_of"]),
        portfolio_state=_decode_dc(
            obj["portfolio_state"],
            PortfolioState,
            {
                "holdings": lambda v: _ordered(
                    v, meta.holding_order, lambda x: _num(x, lo=0)
                )
            },
        ),
        market_snapshot=_market(obj["market_snapshot"], meta.market_asset_order),
        strategy_spec=_decode_dc(
            obj["strategy_spec"],
            StrategySpec,
            {
                "target_weights": lambda v: {
                    k: _num(x, lo=0, hi=1) for k, x in _obj(v).items()
                }
            },
        ),
        execution_context=_execution_context(
            obj["execution_context"], meta.market_asset_order
        ),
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
        meta = _metadata(row.replay_json)
        raw_in, raw_res = (
            _load_strict(row.input_json),
            _obj(_load_strict(row.result_json), DecisionResult),
        )
        if canonical_hash({"input": raw_in, "result": raw_res}) != decision_hash:
            _bad()
        if raw_res["decision_engine_version"] != DECISION_ENGINE_VERSION:
            raise ReplayError(
                "REPLAY_UNAVAILABLE",
                "Regenerate the recommendation with the current decision engine.",
            )
        di = _decision_input(raw_in, meta)
        if row.strategy_policy_id != di.strategy_spec.policy_id or canonical_hash(
            di
        ) != canonical_hash(raw_in):
            _bad()
        if row.snapshot_json is None:
            raise ReplayError(
                "REPLAY_UNAVAILABLE", "The recorded market snapshot is unavailable."
            )
        if canonical_hash(di.market_snapshot) != canonical_hash(
            _load_strict(row.snapshot_json)
        ):
            _bad()
        result = decide(di)
        if canonical_hash(result) != canonical_hash(raw_res):
            _bad()
        return ReplayedDecision(decision_hash, di, result, meta)
    except ReplayError:
        raise
    except (ValueError, TypeError, ArithmeticError, KeyError, RuntimeError) as exc:
        raise ReplayError(
            "REPLAY_MISMATCH", "The original recommendation could not be reproduced."
        ) from exc


def recorded_decision(row) -> ReplayedDecision:
    from core.execution import ExecutionResult, FundExecution

    try:
        raw, res = (
            _obj(_load_strict(row.input_json), DecisionInput),
            dict(_obj(_load_strict(row.result_json), DecisionResult)),
        )
        if canonical_hash({"input": raw, "result": res}) != row.decision_hash:
            _bad()
        exe = dict(_obj(res["execution_plan"], ExecutionResult))
        try:
            meta = _metadata(row.replay_json)
        except ReplayError:
            codes = tuple(raw["market_snapshot"]["price_series"])
            meta = ReplayMetadata(
                codes,
                tuple(raw["portfolio_state"]["holdings"]),
                tuple(exe["funds"]),
                "RiskFree" in codes,
            )
        di = _decision_input(raw, meta)
        exe["funds"] = {
            k: FundExecution(**_obj(v, FundExecution)) for k, v in exe["funds"].items()
        }
        res["execution_plan"] = ExecutionResult(**exe)
        res["signal_cutoff"] = _ts(res["signal_cutoff"])
        res["warnings"] = _str_tuple(res["warnings"])
        return ReplayedDecision(row.decision_hash, di, DecisionResult(**res), meta)
    except (KeyError, TypeError, ArithmeticError, ValueError) as exc:
        raise ReplayError(
            "AUDIT_UNAVAILABLE", "The recorded result could not be read."
        ) from exc


def apply_overrides(base: DecisionInput, overrides: dict) -> DecisionInput:
    ctx, changes = base.execution_context, dict(overrides)
    if "rebalance_trim_mode" in changes:
        changes["group_rebalance_trim_mode"] = None
    cash = changes.pop("current_cash", base.portfolio_state.cash)
    if "monthly_budget_delta" in changes:
        changes["monthly_budget"] = ctx.monthly_budget + changes.pop(
            "monthly_budget_delta"
        )
    budget = changes.get("monthly_budget", ctx.monthly_budget)
    if not math.isfinite(budget) or budget < 0:
        raise ReplayError(
            "INVALID_INPUT", "The scenario budget must be finite and nonnegative."
        )
    if changes.get("available_existing_cash", ctx.available_existing_cash) > cash:
        raise ReplayError(
            "INVALID_INPUT", "Available existing cash exceeds scenario cash."
        )
    if "planned_purchase_days" in changes and (
        ctx.planned_purchase_dates
        or changes["planned_purchase_days"] > ctx.planning_period_days
    ):
        raise ReplayError(
            "INVALID_INPUT", "Purchase days conflict with the saved schedule."
        )
    if edits := changes.pop("investment_limits", ()):
        limits = dict(ctx.investment_limits)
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
                **{k: v for k, v in edit.items() if k != "code"},
            }
        changes["investment_limits"] = limits
    return replace(
        base,
        portfolio_state=replace(base.portfolio_state, cash=cash),
        execution_context=replace(ctx, **changes),
    )
