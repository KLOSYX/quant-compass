"""Local tool runtime, schema generation, read-only workbench tools, and portfolio diagnostics."""

from dataclasses import dataclass
import json
from typing import Annotated, Callable, Literal

from pydantic import Field, ValidationError, model_validator

from agent.workbench_context import DecisionHash, StrictModel, WorkbenchContext
from core.audit import (
    AuditUnavailable,
    ReplayError,
    read_audit_decision,
    read_decision_history,
    read_previous_decision_hash,
    recorded_decision,
)
from core.portfolio_diagnostics import (
    classify_drift_direction,
    compare_plan_drift,
    compute_plan_drift,
    scan_portfolio_risks,
)
from core.recommendation_summary import summarize_recommendation

CARD_BYTES = 48 * 1024
PROJECTION_BYTES = 8 * 1024
_FEE_ROW_KEYS = (
    "code",
    "bucket",
    "gross_buy",
    "net_buy",
    "buy_fee",
    "gross_sell",
    "net_sale_proceeds",
    "sell_fee",
)
_DEV_ROW_KEYS = ("code", "bucket", "target_deviation")
_HISTORY_DELTA_KEYS = (
    "monthly_budget",
    "opening_cash",
    "gross_buy",
    "gross_sell",
    "transaction_fees",
    "cash_after",
    "pending_after",
)
_LIMITED_KEYS = (
    "code",
    "monthly_buy_limit",
    "gross_buy",
    "limit_applied",
    "unspent_reason",
)


@dataclass(frozen=True)
class ToolOutcome:
    status: Literal["ok", "unavailable", "error"]
    data: dict | None = None
    model_data: dict | None = None
    error: dict | None = None


def encode_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def tool_failure(code, message, *, unavailable=False, retryable=False):
    return ToolOutcome(
        status="unavailable" if unavailable else "error",
        error={"code": code, "message": message, "retryable": retryable},
    )


def json_schema_for(model, *, keep_null_fields: set[str] = frozenset()) -> dict:
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def resolve(node, prop_name=None):
        if isinstance(node, list):
            return [resolve(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return resolve(defs[node["$ref"].split("/")[-1]], prop_name)
        if "anyOf" in node:
            opts = [resolve(o, prop_name) for o in node["anyOf"]]
            non_null = [o for o in opts if o != {"type": "null"}]
            if len(non_null) == 1 and len(opts) == 2:
                inner = dict(non_null[0])
                if prop_name in keep_null_fields and "type" in inner:
                    inner["type"] = [inner["type"], "null"]
                return inner
            return {"anyOf": opts}
        out = {
            k: resolve(v, k if node.get("type") == "object" else None)
            for k, v in node.items()
            if k != "title"
        }
        if "properties" in out:
            out["properties"] = {
                pk: resolve(pv, pk) for pk, pv in out["properties"].items()
            }
            out.setdefault("additionalProperties", False)
        return out

    return resolve(raw)


@dataclass(frozen=True)
class LocalTool:
    name: str
    description: str
    parameters: dict
    execute: Callable[[WorkbenchContext, object], ToolOutcome]


@dataclass(frozen=True)
class ToolCall:
    tool_id: str
    tool: str
    turn_id: str
    call_id: str
    outcome: ToolOutcome

    def browser_card(self) -> dict:
        return {
            "tool": self.tool,
            "tool_id": self.tool_id,
            "status": self.outcome.status,
            "data": self.outcome.data,
            "error": self.outcome.error,
        }


def execute_bounded(
    tool: LocalTool, context: WorkbenchContext, arguments: object
) -> ToolOutcome:
    try:
        outcome = tool.execute(context, arguments)
        card = {"status": outcome.status, "data": outcome.data, "error": outcome.error}
        if (
            len(encode_json(card).encode("utf-8")) > CARD_BYTES
            or len(encode_json(outcome.model_data).encode("utf-8")) > PROJECTION_BYTES
        ):
            return tool_failure(
                "RESULT_TOO_LARGE", "The tool result exceeds its size limit."
            )
        return outcome
    except Exception:
        return tool_failure("TOOL_ERROR", "The workbench tool could not finish.")


def checked_tool(name, description, model, handler, *, parameters=None):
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

    return LocalTool(name, description, parameters or json_schema_for(model), execute)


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


def _plan_categories(
    context, plan, *, fallback_to_context: bool = False
) -> dict[str, str]:
    assets = (
        context.plan.meta.assets
        if context.plan.meta
        else (context.assets if fallback_to_context else [])
    )
    cats = {a.code: a.category for a in assets if a.category}
    if plan.metadata.project_risk_free and "RiskFree" not in cats:
        cats["RiskFree"] = "cash_equivalent"
    return cats


def summary_of(context, plan):
    return summarize_recommendation(
        plan.decision_input,
        plan.result,
        plan.metadata.unique_fund_codes,
        project_risk_free=plan.metadata.project_risk_free,
        asset_categories=_plan_categories(context, plan),
    )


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


class DiagnosticsArgs(StrictModel):
    include_previous_comparison: bool = True
    window_months: Literal[3, 6, 12] = 12


def _asset_names(context) -> dict[str, str]:
    source = context.plan.meta.assets if context.plan.meta else context.assets
    return {a.code: a.name for a in source if a.name}


def _filter_visible(mapping: dict | None, visible) -> dict:
    return {k: v for k, v in (mapping or {}).items() if k in visible}


def _reconcile(context, args):
    plan = saved_plan(context)
    summary = summary_of(context, plan)
    diag = plan.result.execution_plan.allocation_diagnostics or {}
    reb = summary.metrics.get("rebalancing") or {}
    names = _asset_names(context)
    extra = {
        "allocation_status": summary.metrics.get("allocation_status"),
        "fallback_used": summary.metrics.get("fallback_used"),
        "rebalancing_status": reb.get("status"),
        "rebalancing_policy_decision": reb.get("policy_decision"),
        "tracking_error_before": diag.get("tracking_error_before"),
        "tracking_error_after": diag.get("tracking_error_after"),
        "min_purchase_amount": plan.decision_input.execution_context.min_purchase_amount,
    }
    sections = {**summary.reconciliation(), **extra}
    if args.scope != "all":
        sections = {**summary.common, **extra, args.scope: sections[args.scope]}
    data = {
        "decision_hash": plan.decision_hash,
        "as_of": plan.decision_input.as_of.isoformat(),
        "plan_status": context.plan.status,
        "scope": args.scope,
        "asset_names": names,
        "summary": sections,
    }
    brief = dict(sections)
    visible = list(summary.rows)[:10]
    for sec, allowed in (("fees", _FEE_ROW_KEYS), ("deviations", _DEV_ROW_KEYS)):
        if sec not in brief:
            continue
        val = dict(brief[sec])
        rows = val["rows"]
        val["rows"] = [{k: r[k] for k in allowed} for r in rows if r["code"] in visible]
        val["row_count"], val["omitted_count"] = len(rows), len(rows) - len(val["rows"])
        for fn in ("target_deviations", "group_target_deviations"):
            if fn in val:
                val[fn] = _filter_visible(val[fn], visible)
        brief[sec] = val
    if "settlement" in brief:
        sett = dict(brief["settlement"])
        buys = sett["conditional_buys_after_settlement"]
        sett["conditional_buys_after_settlement"] = _filter_visible(buys, visible)
        sett["conditional_buy_count"] = len(buys)
        brief["settlement"] = sett
    model = {
        **{k: v for k, v in data.items() if k != "decision_hash"},
        "asset_names": _filter_visible(names, visible),
        "summary": brief,
    }
    return ToolOutcome("ok", data, model)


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
    model = (
        {**data, "summary": {k: v for k, v in summary.items() if k != "decision_hash"}}
        if summary and section == "recommendation"
        else dict(data)
    )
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

        def _diff_opt(key: str) -> float | None:
            return (
                float(new[key] - old[key])
                if new.get(key) is not None and old.get(key) is not None
                else None
            )

        l1_d = _diff_opt("l1_weight_drift_after")
        delta = {
            **{k: new[k] - old[k] for k in _HISTORY_DELTA_KEYS},
            "l1_weight_drift_after": l1_d,
            "max_abs_weight_drift_after": _diff_opt("max_abs_weight_drift_after"),
            "drift_direction": classify_drift_direction(l1_d),
            "same_target_weights": new["target_weights"] == old["target_weights"],
            "target_weights": {
                k: new["target_weights"].get(k, 0) - old["target_weights"].get(k, 0)
                for k in sorted(
                    new["target_weights"].keys() | old["target_weights"].keys()
                )
            },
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
    brief = [
        {
            **{
                k: v
                for k, v in r.items()
                if k not in {"actual_fills", "target_weights"}
            },
            "actual_fill_count": r["actual_fills"]["count"],
        }
        for r in records
    ]
    return ToolOutcome("ok", data, {**data, "records": brief})


def _weight_band(weight: float | None) -> str | None:
    if weight is None:
        return None
    for thresh, label in (
        (0.75, "ge_75pct"),
        (0.55, "55_to_75pct"),
        (0.40, "40_to_55pct"),
        (0.20, "20_to_40pct"),
    ):
        if weight >= thresh:
            return label
    return "lt_20pct"


def _sanitize_finding(finding: dict | None) -> dict | None:
    if finding is None:
        return None
    ev = dict(finding.get("evidence") or {})
    for key, band_key in (
        ("projected_weight", "projected_weight_band"),
        ("combined_projected_weight", "combined_weight_band"),
        ("projected_exposure", "projected_exposure_band"),
    ):
        if key in ev:
            ev[band_key] = _weight_band(ev.pop(key))
    return {**finding, "evidence": ev}


def _diagnose(context, args: DiagnosticsArgs) -> ToolOutcome:
    plan = saved_plan(context)
    summary = summary_of(context, plan)
    cur_drift = compute_plan_drift(plan.decision_input, plan.result, summary)
    if args.include_previous_comparison:
        prev = (None, None, None, None)
        if (prev_hash := read_previous_decision_hash(plan.decision_hash)) and (
            row := read_audit_decision(prev_hash)
        ):
            try:
                pp = recorded_decision(row)
                prev = (
                    compute_plan_drift(
                        pp.decision_input, pp.result, summary_of(context, pp)
                    ),
                    dict(pp.decision_input.strategy_spec.target_weights),
                    pp.decision_input.as_of.isoformat(),
                    pp.decision_hash,
                )
            except (ReplayError, AuditUnavailable, TypeError, ValueError, KeyError):
                pass
        drift_vs_prev = compare_plan_drift(
            cur_drift,
            prev[0],
            current_target=plan.decision_input.strategy_spec.target_weights,
            previous_target=prev[1],
            previous_as_of=prev[2],
            previous_decision_hash=prev[3],
        )
    else:
        drift_vs_prev = {"status": "not_requested"}

    risks = scan_portfolio_risks(
        plan.decision_input,
        plan.result,
        summary,
        window_months=args.window_months,
        asset_categories=_plan_categories(context, plan, fallback_to_context=True),
    )
    names, visible = _asset_names(context), list(summary.rows)[:10]
    data = {
        "decision_hash": plan.decision_hash,
        "as_of": plan.decision_input.as_of.isoformat(),
        "plan_status": context.plan.status,
        "asset_names": names,
        "drift": cur_drift,
        "drift_vs_previous": drift_vs_prev,
        **{
            k: risks[k]
            for k in (
                "top_hidden_risk",
                "risk_findings",
                "unspent_breakdown",
                "rebalancing",
            )
        },
        "window_months": args.window_months,
    }
    ub = risks["unspent_breakdown"]
    model_data = {
        "as_of": data["as_of"],
        "plan_status": data["plan_status"],
        "asset_names": _filter_visible(names, visible),
        "drift": {
            **cur_drift,
            "top_deviations": [
                {k: it[k] for k in _DEV_ROW_KEYS} for it in cur_drift["top_deviations"]
            ],
        },
        "drift_vs_previous": {
            k: v for k, v in drift_vs_prev.items() if k != "previous_decision_hash"
        },
        "top_hidden_risk": _sanitize_finding(risks["top_hidden_risk"]),
        "risk_findings": [_sanitize_finding(it) for it in risks["risk_findings"][:5]],
        "unspent_breakdown": {
            **ub,
            "limited_assets": [
                {k: it.get(k) for k in _LIMITED_KEYS}
                for it in ub["limited_assets"][:10]
            ],
            "conditional_buys_after_settlement": _filter_visible(
                ub["conditional_buys_after_settlement"], visible
            ),
            "substitute_purchases": _filter_visible(
                ub.get("substitute_purchases"), visible
            ),
        },
        "rebalancing": risks["rebalancing"],
        "window_months": args.window_months,
    }
    return ToolOutcome("ok", data, model_data)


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
DIAGNOSTICS_TOOL = checked_tool(
    "get_portfolio_diagnostics",
    "Compute cross-month allocation drift comparison, detailed cash/limit/settlement unspent breakdown, and ranked portfolio hidden risk findings from the saved plan.",
    DiagnosticsArgs,
    _diagnose,
)
