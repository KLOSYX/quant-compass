"""Local what-if calculations for an explicitly confirmed, current recommendation."""

from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from agent.tools import LocalTool, ToolOutcome, tool_failure
from agent.workbench_context import Code, Money, StrictModel, WorkbenchContext
from core.classification import ASSET_CATEGORIES
from core.decision import decide
from core.decision_replay import ReplayError, apply_overrides, replay_decision
from core.recommendation_summary import recommendation_delta, summarize_recommendation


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
        if not keys or any(getattr(self, key) is None for key in keys):
            raise ValueError("Specify non-null overrides")
        if {"monthly_budget", "monthly_budget_delta"} <= keys:
            raise ValueError("The two budget overrides are mutually exclusive")
        codes = [item.code for item in self.investment_limits or ()]
        if len(set(codes)) != len(codes):
            raise ValueError("Duplicate limit override")
        return self


class WhatIfArgs(StrictModel):
    overrides: Overrides


_NONNEGATIVE_SCHEMA = {"type": "number", "minimum": 0}
_LIMIT_VALUE_SCHEMA = {"type": ["number", "null"], "minimum": 0}
WHAT_IF_PARAMETERS = {
    "type": "object",
    "additionalProperties": False,
    "required": ["overrides"],
    "properties": {
        "overrides": {
            "type": "object",
            "additionalProperties": False,
            "minProperties": 1,
            "not": {"required": ["monthly_budget", "monthly_budget_delta"]},
            "properties": {
                "monthly_budget": _NONNEGATIVE_SCHEMA,
                "monthly_budget_delta": {"type": "number"},
                "current_cash": _NONNEGATIVE_SCHEMA,
                "available_existing_cash": _NONNEGATIVE_SCHEMA,
                "minimum_cash_reserve": _NONNEGATIVE_SCHEMA,
                "rebalance_enabled": {"type": "boolean"},
                "rebalance_trim_mode": {
                    "type": "string",
                    "enum": ["to_band", "to_target"],
                },
                "rebalance_band": {"type": "number", "minimum": 0, "maximum": 1},
                "planned_purchase_days": {"type": "integer", "minimum": 1},
                "investment_limits": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 32,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["code"],
                        "anyOf": [
                            {"required": ["daily_limit"]},
                            {"required": ["monthly_limit"]},
                        ],
                        "properties": {
                            "code": {"type": "string", "minLength": 1, "maxLength": 32},
                            "daily_limit": _LIMIT_VALUE_SCHEMA,
                            "monthly_limit": _LIMIT_VALUE_SCHEMA,
                        },
                    },
                },
            },
        },
    },
}


def _model_projection(data: dict) -> dict:
    before, after = data["baseline"], data["scenario"]
    selected = [
        row
        for row in data["delta"]["rows"]
        if row["code"] not in {"Cash", "PendingCash"}
    ]
    selected.sort(
        key=lambda row: -max(
            abs(row["gross_buy"]), abs(row["gross_sell"]), abs(row["target_deviation"])
        )
    )
    return {
        "kind": "simulation",
        "as_of": data["as_of"],
        "assumptions": data["assumptions"],
        "risk_status": "not_recomputed",
        "baseline": _model_totals(before),
        "scenario": _model_totals(after),
        "row_count": len(selected),
        "omitted_count": max(0, len(selected) - 10),
        "row_changes": selected[:10],
    }


def _model_totals(summary: dict) -> dict:
    return {
        "rebalancing": summary["rebalancing"],
        "monthly_budget": summary["cash"]["monthly_budget"],
        "gross_buy": summary["cash"]["gross_buy"],
        "cash_after": summary["cash"]["cash_after"],
        "cash_reserve_shortfall": summary["cash"]["cash_reserve_shortfall"],
        "transaction_fees": summary["fees"]["transaction_fees"],
        "pending_after": summary["settlement"]["pending_after"],
        "target_reached": summary["deviations"]["target_reached"],
        "group_target_reached": summary["deviations"]["group_target_reached"],
        "constraint_residuals": summary["constraint_residuals"],
        "decision_readiness": summary["decision_readiness"],
        "allocation_status": summary["allocation_status"],
        "fallback_used": summary["fallback_used"],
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
        approved_pool = {asset.code for asset in context.assets}
        if approved_pool - {"RiskFree"} != set(base.metadata.unique_fund_codes) or (
            ("RiskFree" in approved_pool) != base.metadata.project_risk_free
        ):
            return tool_failure(
                "PLAN_STALE",
                "The current asset pool differs from the saved recommendation.",
            )
        overrides = parsed.overrides.model_dump(exclude_unset=True)
        if any(
            item["code"] not in approved_pool
            for item in overrides.get("investment_limits", ())
        ):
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
    submitted_assets = context.plan.meta.assets if context.plan.meta is not None else []
    options = {
        "unique_fund_codes": base.metadata.unique_fund_codes,
        "project_risk_free": base.metadata.project_risk_free,
        "asset_categories": {
            asset.code: asset.category
            for asset in submitted_assets
            if asset.category in ASSET_CATEGORIES
        },
    }
    baseline = summarize_recommendation(base.decision_input, base.result, **options)
    scenario = summarize_recommendation(scenario_input, edited, **options)
    data = {
        "kind": "simulation",
        "base_decision_hash": base.decision_hash,
        "as_of": base.decision_input.as_of.isoformat(),
        "market_snapshot_hash": base.result.market_snapshot_hash,
        "assumptions": overrides,
        "baseline": baseline.scenario_projection(),
        "scenario": scenario.scenario_projection(),
        "delta": recommendation_delta(baseline, scenario),
        "risk_status": "not_recomputed",
        "projected_account_risk": None,
    }
    return ToolOutcome("ok", data=data, model_data=_model_projection(data))


SIMULATION_TOOL = LocalTool(
    name="simulate_what_if",
    description=(
        "Compare an explicitly confirmed current recommendation and a local simulation "
        "at the same market cutoff. Changes are hypothetical and are never saved."
    ),
    parameters=WHAT_IF_PARAMETERS,
    execute=simulate_what_if,
)
