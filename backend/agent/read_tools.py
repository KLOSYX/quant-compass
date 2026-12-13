"""Read-only workbench sections, reconciliation and decision history."""

from typing import Annotated, Literal
from pydantic import Field, ValidationError, model_validator

from agent.tool_schemas import PARAMETERS
from agent.tools import LocalTool, ToolOutcome, tool_failure
from agent.workbench_context import DecisionHash, StrictModel
from core.audit_store import (
    AuditUnavailable,
    read_audit_decision,
    read_decision_history,
)
from core.decision_replay import ReplayError, recorded_decision
from core.portfolio_diagnostics import classify_drift_direction
from core.recommendation_summary import summarize_recommendation


class SectionArgs(StrictModel):
    section: Literal[
        "current", "assets", "frontier", "holdings_budget", "recommendation", "backtest"
    ] = "current"


class ScopeArgs(StrictModel):
    scope: Literal["all", "cash", "fees", "settlement", "deviations"] = "all"


class HistoryArgs(StrictModel):
    mode: Literal["recent", "compare"] = "recent"
    limit: Annotated[int, Field(ge=1, le=10)] = 5
    historical_decision_hash: DecisionHash | None = None

    @model_validator(mode="after")
    def check_selection(self):
        if self.mode == "compare":
            if not self.historical_decision_hash or "limit" in self.model_fields_set:
                raise ValueError("Select a historical decision to compare")
        elif "historical_decision_hash" in self.model_fields_set:
            raise ValueError("Select compare mode for a historical decision")
        return self


def checked_tool(name, description, model, handler):
    def execute(context, raw):
        try:
            args = model.model_validate(raw)
        except ValidationError:
            return tool_failure(
                "INVALID_INPUT", "Invalid arguments for this workbench tool."
            )
        try:
            return handler(context, args)
        except ReplayError as error:
            return tool_failure(error.code, str(error), unavailable=True)
        except (AuditUnavailable, TypeError, KeyError, ValueError, ArithmeticError):
            return tool_failure(
                "AUDIT_UNAVAILABLE",
                "The saved workbench data could not be read.",
                unavailable=True,
            )

    return LocalTool(name, description, PARAMETERS[name], execute)


def saved_plan(context):
    if not context.plan.decision_hash:
        raise ReplayError(
            "PLAN_REQUIRED", "Generate a recommendation in the workbench."
        )
    row = read_audit_decision(context.plan.decision_hash)
    if row is None:
        raise ReplayError(
            "PLAN_REQUIRED", "The recorded recommendation is unavailable."
        )
    return recorded_decision(row)


def summary_of(context, plan):
    assets = context.plan.meta.assets if context.plan.meta else []
    categories = {asset.code: asset.category for asset in assets if asset.category}
    if plan.metadata.project_risk_free and "RiskFree" not in categories:
        categories["RiskFree"] = "cash_equivalent"
    return summarize_recommendation(
        plan.decision_input,
        plan.result,
        plan.metadata.unique_fund_codes,
        project_risk_free=plan.metadata.project_risk_free,
        asset_categories=categories,
    )


def _reconcile(context, args):
    plan = saved_plan(context)
    summary = summary_of(context, plan)
    diagnostics = plan.result.execution_plan.allocation_diagnostics or {}
    rebalancing = summary.metrics.get("rebalancing") or {}
    assets_source = context.plan.meta.assets if context.plan.meta else context.assets
    asset_names = {asset.code: asset.name for asset in assets_source if asset.name}
    extra_common = {
        "allocation_status": summary.metrics.get("allocation_status"),
        "fallback_used": summary.metrics.get("fallback_used"),
        "rebalancing_status": rebalancing.get("status"),
        "rebalancing_policy_decision": rebalancing.get("policy_decision"),
        "tracking_error_before": diagnostics.get("tracking_error_before"),
        "tracking_error_after": diagnostics.get("tracking_error_after"),
        "min_purchase_amount": plan.decision_input.execution_context.min_purchase_amount,
    }
    summary_sections = {**summary.reconciliation(), **extra_common}
    if args.scope != "all":
        summary_sections = {
            **summary.common,
            **extra_common,
            args.scope: summary_sections[args.scope],
        }
    data = {
        "decision_hash": plan.decision_hash,
        "as_of": plan.decision_input.as_of.isoformat(),
        "plan_status": context.plan.status,
        "scope": args.scope,
        "asset_names": asset_names,
        "summary": summary_sections,
    }
    brief = dict(summary_sections)
    visible = list(summary.rows)[:10]
    for section in ("fees", "deviations"):
        if section in brief:
            value = dict(brief[section])
            rows = value["rows"]
            allowed = (
                (
                    "code",
                    "bucket",
                    "gross_buy",
                    "net_buy",
                    "buy_fee",
                    "gross_sell",
                    "net_sale_proceeds",
                    "sell_fee",
                )
                if section == "fees"
                else ("code", "bucket", "target_deviation")
            )
            value["rows"] = [
                {key: row[key] for key in allowed}
                for row in rows
                if row["code"] in visible
            ]
            value["row_count"] = len(rows)
            value["omitted_count"] = len(rows) - len(value["rows"])
            for field in ("target_deviations", "group_target_deviations"):
                if field in value:
                    value[field] = {
                        k: v for k, v in value[field].items() if k in visible
                    }
            brief[section] = value
    if "settlement" in brief:
        settlement = dict(brief["settlement"])
        buys = settlement["conditional_buys_after_settlement"]
        settlement["conditional_buys_after_settlement"] = {
            k: v for k, v in buys.items() if k in visible
        }
        settlement["conditional_buy_count"] = len(buys)
        brief["settlement"] = settlement
    return ToolOutcome(
        "ok",
        data,
        {
            k: v
            for k, v in {
                **data,
                "asset_names": {k: v for k, v in asset_names.items() if k in visible},
                "summary": brief,
            }.items()
            if k != "decision_hash"
        },
    )


def _snapshot(context, args):
    section = context.stage if args.section == "current" else args.section
    status, cutoff = "available", None
    if section == "recommendation":
        if context.plan.decision_hash:
            plan = saved_plan(context)
            totals = summary_of(context, plan)
            cutoff = plan.decision_input.as_of.isoformat()
            summary = {
                "source": "audit",
                "decision_hash": plan.decision_hash,
                "decision_readiness": plan.result.decision_readiness,
                "cash": totals.cash,
                "transaction_fees": totals.fees["transaction_fees"],
                "pending_after": totals.settlement["pending_after"],
            }
            status = "stale" if context.plan.status == "stale" else "available"
        else:
            summary, status = None, "unavailable"
    elif section == "assets":
        summary = {
            "source": "workbench",
            "assets": [a.model_dump() for a in context.assets],
        }
        status = "available" if context.assets else "unavailable"
    elif section == "frontier":
        summary = (
            context.analysis.model_dump(by_alias=True) if context.analysis else None
        )
        if summary:
            cutoff = summary["as_of"]
            summary.update(
                source="workbench",
                confirmed_target_weights=context.confirmed_target_weights,
            )
    elif section == "holdings_budget":
        summary = context.budget.model_dump() if context.budget else None
        if summary:
            summary.update(
                source="workbench",
                target_confirmed=context.confirmed_target_weights is not None,
            )
    else:
        summary = context.backtest.model_dump() if context.backtest else None
        if summary:
            cutoff = summary["end_date"]
            status = "stale" if summary["status"] == "stale" else "available"
            summary["source"] = "workbench"
    data = {
        "section": section,
        "stage": context.stage,
        "as_of": cutoff,
        "status": status if summary is not None else "unavailable",
        "plan_status": context.plan.status,
        "summary": summary,
    }
    model = dict(data)
    if summary and section == "recommendation":
        model["summary"] = {k: v for k, v in summary.items() if k != "decision_hash"}
    return ToolOutcome("ok", data, model)


def _history(context, args):
    comparison = None
    if args.mode == "compare":
        current = context.plan.decision_hash
        if not current:
            raise ReplayError(
                "PLAN_REQUIRED",
                "A generated recommendation is required for comparison.",
            )
        historical = args.historical_decision_hash
        records = read_decision_history(2, (current, historical))
        by_id = {r["decision_hash"]: r for r in records}
        if current not in by_id or historical not in by_id:
            raise ReplayError(
                "DECISION_NOT_FOUND", "The selected decision could not be found."
            )
        new, old = by_id[current], by_id[historical]
        fields = (
            "monthly_budget",
            "opening_cash",
            "gross_buy",
            "gross_sell",
            "transaction_fees",
            "cash_after",
            "pending_after",
        )
        delta = {k: new[k] - old[k] for k in fields}
        l1_new = new.get("l1_weight_drift_after")
        l1_old = old.get("l1_weight_drift_after")
        l1_delta = (
            float(l1_new - l1_old)
            if l1_new is not None and l1_old is not None
            else None
        )
        max_new = new.get("max_abs_weight_drift_after")
        max_old = old.get("max_abs_weight_drift_after")
        delta["l1_weight_drift_after"] = l1_delta
        delta["max_abs_weight_drift_after"] = (
            float(max_new - max_old)
            if max_new is not None and max_old is not None
            else None
        )
        delta["drift_direction"] = classify_drift_direction(l1_delta)
        delta["same_target_weights"] = new["target_weights"] == old["target_weights"]
        delta["target_weights"] = {
            k: new["target_weights"].get(k, 0) - old["target_weights"].get(k, 0)
            for k in sorted(new["target_weights"].keys() | old["target_weights"].keys())
        }
        comparison = {
            "current_decision_hash": current,
            "historical_decision_hash": historical,
            "plan_status": context.plan.status,
            "delta": delta,
        }
    else:
        records = read_decision_history(args.limit)
    data = {"mode": args.mode, "records": records, "comparison": comparison}
    brief_records = [
        {
            **{
                k: v
                for k, v in record.items()
                if k not in {"actual_fills", "target_weights"}
            },
            "actual_fill_count": record["actual_fills"]["count"],
        }
        for record in records
    ]
    return ToolOutcome("ok", data, {**data, "records": brief_records})


SNAPSHOT_TOOL = checked_tool(
    "get_workbench_snapshot",
    "Read one section of the current workbench.",
    SectionArgs,
    _snapshot,
)
RECONCILIATION_TOOL = checked_tool(
    "explain_plan_reconciliation",
    "Explain the saved plan's cash, fees, settlement or deviations.",
    ScopeArgs,
    _reconcile,
)
HISTORY_TOOL = checked_tool(
    "get_decision_history",
    "Read recent plans or compare one historical plan with the bound plan. Fills are reported separately.",
    HistoryArgs,
    _history,
)
