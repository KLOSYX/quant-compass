"""Deterministic pre/post-trade investment-sleeve drift and cross-month comparison."""

from __future__ import annotations

import json
import math
from typing import Any, Mapping

from core.decision import DecisionInput, DecisionResult
from core.recommendation_summary import RecommendationSummary

DRIFT_TOLERANCE = 1e-4


def _reject_non_finite(_token: str):
    raise ValueError("Non-finite JSON constant")


def _finite_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Expected finite number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError("Expected finite number")
    return out


def _invested_drift_from_maps(
    current_map: Mapping[str, float],
    target_map: Mapping[str, float],
    after_map: Mapping[str, float],
) -> dict[str, Any]:
    codes = tuple(dict.fromkeys([*target_map, *current_map, *after_map]))
    total_target = sum(max(0.0, float(target_map.get(c, 0.0))) for c in codes)
    total_before = sum(max(0.0, float(current_map.get(c, 0.0))) for c in codes)
    total_after = sum(max(0.0, float(after_map.get(c, 0.0))) for c in codes)

    def _sleeve_metrics(actual_map: Mapping[str, float], actual_total: float):
        if total_target <= 1e-9 or actual_total <= 1e-9:
            return None, None
        diffs = [
            abs(
                max(0.0, float(actual_map.get(c, 0.0))) / actual_total
                - max(0.0, float(target_map.get(c, 0.0))) / total_target
            )
            for c in codes
        ]
        return float(0.5 * sum(diffs)), float(max(diffs, default=0.0))

    l1_before, max_before = _sleeve_metrics(current_map, total_before)
    l1_after, max_after = _sleeve_metrics(after_map, total_after)
    total_currency_dev = float(
        sum(
            abs(float(after_map.get(c, 0.0)) - float(target_map.get(c, 0.0)))
            for c in codes
        )
    )
    return {
        "l1_weight_drift_before": l1_before,
        "l1_weight_drift_after": l1_after,
        "max_abs_weight_drift_before": max_before,
        "max_abs_weight_drift_after": max_after,
        "total_currency_deviation_after": total_currency_dev,
    }


def extract_recorded_drift(input_json: str, result_json: str) -> dict[str, Any]:
    """Safely derive post-trade drift summary from archived decision JSON strings."""
    empty = {
        "l1_weight_drift_after": None,
        "max_abs_weight_drift_after": None,
        "target_reached": None,
        "unspent_amount": None,
    }
    try:
        raw_input = json.loads(input_json, parse_constant=_reject_non_finite)
        raw_result = json.loads(result_json, parse_constant=_reject_non_finite)
        if not isinstance(raw_input, dict) or not isinstance(raw_result, dict):
            return empty
        plan = raw_result.get("execution_plan")
        if not isinstance(plan, dict):
            return empty
        funds = plan.get("funds")
        if not isinstance(funds, dict):
            return empty
        current_map: dict[str, float] = {}
        target_map: dict[str, float] = {}
        after_map: dict[str, float] = {}
        for code, item in funds.items():
            if not isinstance(item, dict):
                continue
            current_map[code] = _finite_float(item.get("current_holding"))
            target_map[code] = _finite_float(item.get("target_holding"))
            after_map[code] = _finite_float(item.get("executable_holding"))
        spec = raw_input.get("strategy_spec")
        target_weights = spec.get("target_weights") if isinstance(spec, dict) else {}
        if not isinstance(target_weights, dict):
            target_weights = {}
        rf_target = _finite_float(plan.get("target_risk_free"))
        rf_after = _finite_float(plan.get("risk_free_after"))
        rf_before = _finite_float(plan.get("current_risk_free"))
        if (
            "RiskFree" in target_weights
            or rf_target > 1e-9
            or rf_after > 1e-9
            or rf_before > 1e-9
        ):
            current_map["RiskFree"] = rf_before
            target_map["RiskFree"] = rf_target
            after_map["RiskFree"] = rf_after
        metrics = _invested_drift_from_maps(current_map, target_map, after_map)
        shortfall = _finite_float(plan.get("cash_reserve_shortfall"))
        target_reached = (
            all(
                abs(after_map.get(c, 0.0) - target_map.get(c, 0.0)) <= 0.01
                for c in set(target_map) | set(after_map)
            )
            and shortfall <= 0.01
        )
        diagnostics = plan.get("allocation_diagnostics")
        unspent = (
            diagnostics.get("unspent_budget") if isinstance(diagnostics, dict) else None
        )
        return {
            "l1_weight_drift_after": metrics["l1_weight_drift_after"],
            "max_abs_weight_drift_after": metrics["max_abs_weight_drift_after"],
            "target_reached": target_reached,
            "unspent_amount": _finite_float(unspent) if unspent is not None else None,
        }
    except (TypeError, ValueError, KeyError, AttributeError):
        return empty


def compute_plan_drift(
    decision_input: DecisionInput,
    result: DecisionResult,
    summary: RecommendationSummary,
) -> dict[str, Any]:
    """Compute pre-trade and post-trade investment-sleeve drift metrics."""
    invested_rows = [
        row for row in summary.rows.values() if row["bucket"] in {"Risk", "RiskFree"}
    ]
    current_map = {row["code"]: row["current_holding"] for row in invested_rows}
    target_map = {row["code"]: row["target_holding"] for row in invested_rows}
    after_map = {row["code"]: row["executable_holding"] for row in invested_rows}
    metrics = _invested_drift_from_maps(current_map, target_map, after_map)

    diagnostics = result.execution_plan.allocation_diagnostics or {}
    te_before = diagnostics.get("tracking_error_before")
    te_after = diagnostics.get("tracking_error_after")
    top_deviations = sorted(
        (
            {
                "code": row["code"],
                "bucket": row["bucket"],
                "current_holding": row["current_holding"],
                "target_holding": row["target_holding"],
                "executable_holding": row["executable_holding"],
                "executable_weight": row["executable_weight"],
                "target_deviation": row["target_deviation"],
            }
            for row in invested_rows
        ),
        key=lambda item: -abs(item["target_deviation"]),
    )[:5]
    return {
        **metrics,
        "tracking_error_before": float(te_before) if te_before is not None else None,
        "tracking_error_after": float(te_after) if te_after is not None else None,
        "target_reached": summary.deviations["target_reached"],
        "group_target_reached": summary.deviations["group_target_reached"],
        "top_deviations": top_deviations,
    }


def classify_drift_direction(delta: float | None) -> str | None:
    if delta is None or not math.isfinite(delta):
        return None
    if delta < -DRIFT_TOLERANCE:
        return "narrowed"
    if delta > DRIFT_TOLERANCE:
        return "widened"
    return "unchanged"


def compare_plan_drift(
    current_drift: Mapping[str, Any],
    previous_drift: Mapping[str, Any] | None,
    *,
    current_target: Mapping[str, float],
    previous_target: Mapping[str, float] | None = None,
    previous_as_of: str | None = None,
    previous_decision_hash: str | None = None,
) -> dict[str, Any]:
    """Compare current post-trade drift against the previous recorded plan."""
    if previous_drift is None:
        return {
            "status": "no_previous_plan",
            "direction": None,
            "previous_as_of": None,
            "previous_decision_hash": None,
            "same_target_weights": None,
            "l1_weight_drift_previous": None,
            "l1_weight_drift_current": current_drift.get("l1_weight_drift_after"),
            "l1_weight_drift_delta": None,
            "max_abs_weight_drift_previous": None,
            "max_abs_weight_drift_current": current_drift.get(
                "max_abs_weight_drift_after"
            ),
            "max_abs_weight_drift_delta": None,
        }
    prev_l1 = previous_drift.get("l1_weight_drift_after")
    curr_l1 = current_drift.get("l1_weight_drift_after")
    l1_delta = (
        float(curr_l1 - prev_l1)
        if prev_l1 is not None and curr_l1 is not None
        else None
    )
    prev_max = previous_drift.get("max_abs_weight_drift_after")
    curr_max = current_drift.get("max_abs_weight_drift_after")
    max_delta = (
        float(curr_max - prev_max)
        if prev_max is not None and curr_max is not None
        else None
    )
    same_target = (
        dict(current_target) == dict(previous_target)
        if previous_target is not None
        else None
    )
    return {
        "status": "compared",
        "direction": classify_drift_direction(l1_delta),
        "previous_as_of": previous_as_of,
        "previous_decision_hash": previous_decision_hash,
        "same_target_weights": same_target,
        "l1_weight_drift_previous": prev_l1,
        "l1_weight_drift_current": curr_l1,
        "l1_weight_drift_delta": l1_delta,
        "max_abs_weight_drift_previous": prev_max,
        "max_abs_weight_drift_current": curr_max,
        "max_abs_weight_drift_delta": max_delta,
    }
