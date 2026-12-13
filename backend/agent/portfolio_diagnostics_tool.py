"""Read-only portfolio diagnostics tool: cross-month drift, unspent breakdown, and hidden risks."""

from typing import Literal

from agent.read_tools import checked_tool, saved_plan, summary_of
from agent.tools import ToolOutcome
from agent.workbench_context import StrictModel
from core.audit_store import (
    AuditUnavailable,
    read_audit_decision,
    read_previous_decision_hash,
)
from core.decision_replay import ReplayError, recorded_decision
from core.portfolio_diagnostics import (
    compare_plan_drift,
    compute_plan_drift,
    scan_portfolio_risks,
)


class DiagnosticsArgs(StrictModel):
    include_previous_comparison: bool = True
    window_months: Literal[3, 6, 12] = 12


def _asset_names(context) -> dict[str, str]:
    source = context.plan.meta.assets if context.plan.meta else context.assets
    return {asset.code: asset.name for asset in source if asset.name}


def _previous_drift(context, current_hash: str):
    prev_hash = read_previous_decision_hash(current_hash)
    if not prev_hash:
        return None, None, None, None
    row = read_audit_decision(prev_hash)
    if row is None:
        return None, None, None, None
    try:
        prev_plan = recorded_decision(row)
        prev_summary = summary_of(context, prev_plan)
        prev_drift = compute_plan_drift(
            prev_plan.decision_input, prev_plan.result, prev_summary
        )
        return (
            prev_drift,
            dict(prev_plan.decision_input.strategy_spec.target_weights),
            prev_plan.decision_input.as_of.isoformat(),
            prev_plan.decision_hash,
        )
    except (ReplayError, AuditUnavailable, TypeError, ValueError, KeyError):
        return None, None, None, None


def _diagnose(context, args: DiagnosticsArgs) -> ToolOutcome:
    plan = saved_plan(context)
    summary = summary_of(context, plan)
    current_drift = compute_plan_drift(plan.decision_input, plan.result, summary)
    if args.include_previous_comparison:
        prev_drift, prev_target, prev_as_of, prev_hash = _previous_drift(
            context, plan.decision_hash
        )
        drift_vs_previous = compare_plan_drift(
            current_drift,
            prev_drift,
            current_target=plan.decision_input.strategy_spec.target_weights,
            previous_target=prev_target,
            previous_as_of=prev_as_of,
            previous_decision_hash=prev_hash,
        )
    else:
        drift_vs_previous = {"status": "not_requested"}

    risks = scan_portfolio_risks(
        plan.decision_input,
        plan.result,
        summary,
        window_months=args.window_months,
    )
    names = _asset_names(context)
    data = {
        "decision_hash": plan.decision_hash,
        "as_of": plan.decision_input.as_of.isoformat(),
        "plan_status": context.plan.status,
        "asset_names": names,
        "drift": current_drift,
        "drift_vs_previous": drift_vs_previous,
        "top_hidden_risk": risks["top_hidden_risk"],
        "risk_findings": risks["risk_findings"],
        "unspent_breakdown": risks["unspent_breakdown"],
        "rebalancing": risks["rebalancing"],
        "window_months": args.window_months,
    }
    visible_codes = list(summary.rows)[:10]
    unspent_brief = dict(risks["unspent_breakdown"])
    unspent_brief["limited_assets"] = unspent_brief["limited_assets"][:10]
    unspent_brief["conditional_buys_after_settlement"] = {
        k: v
        for k, v in unspent_brief["conditional_buys_after_settlement"].items()
        if k in visible_codes
    }
    drift_brief = {
        **current_drift,
        "top_deviations": [
            {
                k: item[k]
                for k in ("code", "bucket", "executable_weight", "target_deviation")
            }
            for item in current_drift["top_deviations"]
        ],
    }
    drift_prev_brief = {
        k: v for k, v in drift_vs_previous.items() if k != "previous_decision_hash"
    }
    model_data = {
        "as_of": data["as_of"],
        "plan_status": data["plan_status"],
        "asset_names": {k: v for k, v in names.items() if k in visible_codes},
        "drift": drift_brief,
        "drift_vs_previous": drift_prev_brief,
        "top_hidden_risk": risks["top_hidden_risk"],
        "risk_findings": risks["risk_findings"][:5],
        "unspent_breakdown": unspent_brief,
        "rebalancing": risks["rebalancing"],
        "window_months": args.window_months,
    }
    return ToolOutcome("ok", data, model_data)


DIAGNOSTICS_TOOL = checked_tool(
    "get_portfolio_diagnostics",
    (
        "Compute cross-month allocation drift comparison, detailed cash/limit/settlement "
        "unspent breakdown, and ranked portfolio hidden risk findings from the saved plan."
    ),
    DiagnosticsArgs,
    _diagnose,
)
