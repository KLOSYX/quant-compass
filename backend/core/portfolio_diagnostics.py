"""Deterministic investment-sleeve drift, hidden-risk scanning, and unspent cash diagnostics."""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
from typing import Any

import pandas as pd

from core.decision import DecisionInput, DecisionResult
from core.domain import NO_OBSERVATIONS_AT_CUTOFF, finite_number
from core.recommendation_summary import RecommendationSummary
from core.risk import calculate_nav_max_drawdown

DRIFT_TOLERANCE = 1e-4
HIGH_CORRELATION_THRESHOLD = 0.80
SINGLE_ASSET_CONCENTRATION_THRESHOLD = 0.40
CATEGORY_CONCENTRATION_THRESHOLD = 0.65
TOP2_CONCENTRATION_THRESHOLD = 0.75
MIN_CORR_WEIGHT = 0.05
_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
_DEV_COLS = (
    "code",
    "bucket",
    "current_holding",
    "target_holding",
    "executable_holding",
    "executable_weight",
    "target_deviation",
)


def _opt_float(val: Any) -> float:
    return 0.0 if val is None else finite_number(val, "audit value")


def _invested_drift_from_maps(
    cur: Mapping[str, float], tgt: Mapping[str, float], aft: Mapping[str, float]
) -> dict[str, Any]:
    codes = tuple(dict.fromkeys([*tgt, *cur, *aft]))
    tot_t = sum(max(0.0, float(tgt.get(c, 0.0))) for c in codes)

    def sleeve(amap: Mapping[str, float]):
        tot_a = sum(max(0.0, float(amap.get(c, 0.0))) for c in codes)
        if tot_t <= 1e-9 or tot_a <= 1e-9:
            return None, None
        diffs = [
            abs(
                max(0.0, float(amap.get(c, 0.0))) / tot_a
                - max(0.0, float(tgt.get(c, 0.0))) / tot_t
            )
            for c in codes
        ]
        return float(0.5 * sum(diffs)), float(max(diffs, default=0.0))

    l1_b, mx_b = sleeve(cur)
    l1_a, mx_a = sleeve(aft)
    return {
        "l1_weight_drift_before": l1_b,
        "l1_weight_drift_after": l1_a,
        "max_abs_weight_drift_before": mx_b,
        "max_abs_weight_drift_after": mx_a,
        "total_currency_deviation_after": float(
            sum(abs(float(aft.get(c, 0.0)) - float(tgt.get(c, 0.0))) for c in codes)
        ),
    }


def _reject_non_finite(_token: str):
    raise ValueError("Non-finite JSON constant")


def extract_recorded_drift(input_json: str, result_json: str) -> dict[str, Any]:
    empty = dict.fromkeys(
        (
            "l1_weight_drift_after",
            "max_abs_weight_drift_after",
            "target_reached",
            "unspent_amount",
        )
    )
    try:
        raw_in, raw_res = (
            json.loads(input_json, parse_constant=_reject_non_finite),
            json.loads(result_json, parse_constant=_reject_non_finite),
        )
        plan = (
            raw_res.get("execution_plan")
            if isinstance(raw_in, dict) and isinstance(raw_res, dict)
            else None
        )
        funds = plan.get("funds") if isinstance(plan, dict) else None
        if not isinstance(funds, dict):
            return empty
        cur, tgt, aft = {}, {}, {}
        for c, item in funds.items():
            if isinstance(item, dict):
                cur[c], tgt[c], aft[c] = (
                    _opt_float(item.get("current_holding")),
                    _opt_float(item.get("target_holding")),
                    _opt_float(item.get("executable_holding")),
                )
        spec = raw_in.get("strategy_spec")
        tw = (
            spec.get("target_weights")
            if isinstance(spec, dict) and isinstance(spec.get("target_weights"), dict)
            else {}
        )
        rf_b, rf_t, rf_a = (
            _opt_float(plan.get("current_risk_free")),
            _opt_float(plan.get("target_risk_free")),
            _opt_float(plan.get("risk_free_after")),
        )
        if "RiskFree" in tw or max(rf_b, rf_t, rf_a) > 1e-9:
            cur["RiskFree"], tgt["RiskFree"], aft["RiskFree"] = rf_b, rf_t, rf_a
        m = _invested_drift_from_maps(cur, tgt, aft)
        reached = (
            all(
                abs(aft.get(c, 0.0) - tgt.get(c, 0.0)) <= 0.01
                for c in set(tgt) | set(aft)
            )
            and _opt_float(plan.get("cash_reserve_shortfall")) <= 0.01
        )
        diag = plan.get("allocation_diagnostics")
        unspent = diag.get("unspent_budget") if isinstance(diag, dict) else None
        return {
            "l1_weight_drift_after": m["l1_weight_drift_after"],
            "max_abs_weight_drift_after": m["max_abs_weight_drift_after"],
            "target_reached": reached,
            "unspent_amount": _opt_float(unspent) if unspent is not None else None,
        }
    except (TypeError, ValueError, KeyError, AttributeError):
        return empty


def compute_plan_drift(
    decision_input: DecisionInput,
    result: DecisionResult,
    summary: RecommendationSummary,
) -> dict[str, Any]:
    rows = [r for r in summary.rows.values() if r["bucket"] in {"Risk", "RiskFree"}]
    m = _invested_drift_from_maps(
        {r["code"]: r["current_holding"] for r in rows},
        {r["code"]: r["target_holding"] for r in rows},
        {r["code"]: r["executable_holding"] for r in rows},
    )
    diag = result.execution_plan.allocation_diagnostics or {}
    return {
        **m,
        "tracking_error_before": float(diag["tracking_error_before"])
        if diag.get("tracking_error_before") is not None
        else None,
        "tracking_error_after": float(diag["tracking_error_after"])
        if diag.get("tracking_error_after") is not None
        else None,
        "target_reached": summary.deviations["target_reached"],
        "group_target_reached": summary.deviations["group_target_reached"],
        "top_deviations": sorted(
            ({k: r[k] for k in _DEV_COLS} for r in rows),
            key=lambda x: -abs(x["target_deviation"]),
        )[:5],
    }


def classify_drift_direction(delta: float | None) -> str | None:
    if delta is None or not math.isfinite(delta):
        return None
    return (
        "narrowed"
        if delta < -DRIFT_TOLERANCE
        else ("widened" if delta > DRIFT_TOLERANCE else "unchanged")
    )


def compare_plan_drift(
    current_drift: Mapping[str, Any],
    previous_drift: Mapping[str, Any] | None,
    *,
    current_target: Mapping[str, float],
    previous_target: Mapping[str, float] | None = None,
    previous_as_of: str | None = None,
    previous_decision_hash: str | None = None,
) -> dict[str, Any]:
    cl1, cmx = (
        current_drift.get("l1_weight_drift_after"),
        current_drift.get("max_abs_weight_drift_after"),
    )
    if previous_drift is None:
        return {
            "status": "no_previous_plan",
            "direction": None,
            "previous_as_of": None,
            "previous_decision_hash": None,
            "same_target_weights": None,
            "l1_weight_drift_previous": None,
            "l1_weight_drift_current": cl1,
            "l1_weight_drift_delta": None,
            "max_abs_weight_drift_previous": None,
            "max_abs_weight_drift_current": cmx,
            "max_abs_weight_drift_delta": None,
        }
    pl1, pmx = (
        previous_drift.get("l1_weight_drift_after"),
        previous_drift.get("max_abs_weight_drift_after"),
    )
    l1_d = float(cl1 - pl1) if pl1 is not None and cl1 is not None else None
    mx_d = float(cmx - pmx) if pmx is not None and cmx is not None else None
    return {
        "status": "compared",
        "direction": classify_drift_direction(l1_d),
        "previous_as_of": previous_as_of,
        "previous_decision_hash": previous_decision_hash,
        "same_target_weights": dict(current_target) == dict(previous_target)
        if previous_target is not None
        else None,
        "l1_weight_drift_previous": pl1,
        "l1_weight_drift_current": cl1,
        "l1_weight_drift_delta": l1_d,
        "max_abs_weight_drift_previous": pmx,
        "max_abs_weight_drift_current": cmx,
        "max_abs_weight_drift_delta": mx_d,
    }


def verified_total_return_series(
    decision_input: DecisionInput, code: str
) -> tuple[pd.Series | None, str | None]:
    snap = decision_input.market_snapshot
    if (item := snap.total_return_series.get(code)) is None:
        return None, "no_saved_series"
    if snap.source == item.source == "akshare:eastmoney":
        return None, "observation_dates_unverified"
    q = snap.return_quality[code]
    if NO_OBSERVATIONS_AT_CUTOFF in q.warnings:
        return None, NO_OBSERVATIONS_AT_CUTOFF
    if (
        q.status not in {"verified", "reconciled"}
        or not q.corporate_action_coverage_complete
    ):
        return None, "unverified_returns"
    if code == "RiskFree" and item.source in {
        "akshare:eastmoney",
        "caller-supplied",
        "missing-risk-free-placeholder",
    }:
        return None, "observed_risk_free_series_unavailable"
    series, cutoff = item.values.copy(), decision_input.as_of
    if series.index.tz is None and cutoff.tz is not None:
        cutoff = cutoff.tz_convert("Asia/Shanghai").tz_localize(None)
    elif series.index.tz is not None and cutoff.tz is None:
        cutoff = cutoff.tz_localize(series.index.tz)
    series = series.loc[series.index <= cutoff]
    if series.empty:
        return None, "no_observations_at_cutoff"
    if series.index.tz is not None:
        series.index = series.index.tz_localize(None)
    series.index = series.index.normalize()
    return series, None


def adjacent_daily_returns(series: pd.Series) -> pd.Series:
    starts, ends = series.index[:-1], series.index[1:]
    days = (ends - starts).days
    adj = (days == 1) | ((days == 3) & (starts.weekday == 4) & (ends.weekday == 0))
    return pd.Series(
        series.pct_change(fill_method=None).iloc[1:].to_numpy(),
        index=pd.MultiIndex.from_arrays([starts, ends]),
    )[adj]


def _risk_findings(
    decision_input: DecisionInput,
    summary: RecommendationSummary,
    *,
    window_months: int,
    asset_categories: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def add(kind, sev, codes, hist, ev):
        findings.append(
            {
                "kind": kind,
                "severity": sev,
                "affected_codes": codes,
                "is_historical_estimate": hist,
                "evidence": ev,
            }
        )

    if (shortfall := float(summary.cash["cash_reserve_shortfall"] or 0.0)) > 0.01:
        add(
            "cash_reserve_shortfall",
            "high",
            ["Cash"],
            False,
            {
                "cash_reserve_shortfall": shortfall,
                "cash_after": summary.cash["cash_after"],
                "minimum_cash_reserve": summary.cash["minimum_cash_reserve"],
            },
        )

    risk_rows = sorted(
        (
            r
            for r in summary.rows.values()
            if r["bucket"] == "Risk" and r["executable_weight"] > 1e-6
        ),
        key=lambda r: -r["executable_weight"],
    )
    verified, daily_rets, q_issues = {}, {}, []
    for row in risk_rows:
        code = row["code"]
        series, reason = verified_total_return_series(decision_input, code)
        if reason is not None or series is None:
            q_issues.append({"code": code, "reason": reason})
            continue
        end = series.index[-1]
        prior = series.loc[: end - pd.DateOffset(months=window_months)]
        sliced = series.loc[prior.index[-1] : end] if not prior.empty else None
        if sliced is None or len(sliced) < 2:
            q_issues.append(
                {
                    "code": code,
                    "reason": "insufficient_history",
                    "window_months": window_months,
                }
            )
            continue
        verified[code] = sliced
        if len(rets := adjacent_daily_returns(sliced)) >= 2:
            daily_rets[code] = rets

    best_pair = None
    corr_cands = [r for r in risk_rows if r["executable_weight"] >= MIN_CORR_WEIGHT]
    for i, left in enumerate(corr_cands):
        if (lr := daily_rets.get(left["code"])) is None:
            continue
        for right in corr_cands[i + 1 :]:
            if (rr := daily_rets.get(right["code"])) is None:
                continue
            aligned = pd.concat([lr, rr], axis=1, join="inner").dropna()
            if len(aligned) < 5 or (aligned.nunique() < 2).any():
                continue
            corr = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
            if math.isfinite(corr) and corr >= HIGH_CORRELATION_THRESHOLD:
                comb = left["executable_weight"] + right["executable_weight"]
                if best_pair is None or corr * comb > best_pair[0]:
                    best_pair = (
                        corr * comb,
                        left["code"],
                        right["code"],
                        corr,
                        len(aligned),
                        comb,
                    )
    if best_pair is not None:
        _, ca, cb, corr, obs, comb = best_pair
        add(
            "high_correlation_overlap",
            "high" if comb >= 0.40 else "medium",
            [ca, cb],
            True,
            {
                "correlation": round(corr, 4),
                "combined_projected_weight": round(comb, 4),
                "window_months": window_months,
                "joint_observations": obs,
            },
        )

    if (
        risk_rows
        and risk_rows[0]["executable_weight"] >= SINGLE_ASSET_CONCENTRATION_THRESHOLD
    ):
        top = risk_rows[0]
        add(
            "concentration_risk",
            "high" if top["executable_weight"] >= 0.55 else "medium",
            [top["code"]],
            False,
            {
                "basis": "single_asset",
                "projected_weight": round(top["executable_weight"], 4),
            },
        )
    else:
        cats = {
            c: v
            for c, v in summary.deviations["projected_category_exposures"].items()
            if c not in {"cash_equivalent", "money_market"}
        }
        top_cat = max(cats.items(), key=lambda x: x[1], default=None)
        if top_cat and top_cat[1] >= CATEGORY_CONCENTRATION_THRESHOLD:
            cm = asset_categories or {}
            cc = [
                r["code"] for r in risk_rows if cm.get(r["code"], "other") == top_cat[0]
            ]
            add(
                "concentration_risk",
                "medium",
                (cc or [r["code"] for r in risk_rows])[:5],
                False,
                {
                    "basis": "category",
                    "category": top_cat[0],
                    "projected_exposure": round(float(top_cat[1]), 4),
                },
            )
        elif (
            len(risk_rows) >= 2
            and (
                comb := risk_rows[0]["executable_weight"]
                + risk_rows[1]["executable_weight"]
            )
            >= TOP2_CONCENTRATION_THRESHOLD
        ):
            add(
                "concentration_risk",
                "medium",
                [risk_rows[0]["code"], risk_rows[1]["code"]],
                False,
                {
                    "basis": "top2_assets",
                    "combined_projected_weight": round(comb, 4),
                },
            )

    hotspot = None
    for row in risk_rows:
        if (sl := verified.get(row["code"])) is None or (
            rt := daily_rets.get(row["code"])
        ) is None:
            continue
        dd, vol = (
            float(calculate_nav_max_drawdown(sl)),
            float(rt.std(ddof=1) * math.sqrt(252)),
        )
        if math.isfinite(dd) and math.isfinite(vol):
            share = row["executable_weight"] * max(abs(dd), vol)
            if hotspot is None or share > hotspot[0]:
                hotspot = (share, row, dd, vol, sl.index[-1].date().isoformat())
    if hotspot is not None:
        _, row, dd, vol, dt = hotspot
        add(
            "volatility_drawdown_hotspot",
            "medium" if abs(dd) >= 0.15 or vol >= 0.20 else "low",
            [row["code"]],
            True,
            {
                "projected_weight": round(row["executable_weight"], 4),
                "max_drawdown": round(dd, 4),
                "annualized_volatility": round(vol, 4),
                "window_months": window_months,
                "as_of": dt,
            },
        )

    unspent, pending = (
        float(summary.cash["unspent_amount"] or 0.0),
        float(summary.settlement["pending_after"] or 0.0),
    )
    if unspent > 0.01 or pending > 0.01 or summary.metrics.get("fallback_used"):
        affected = [
            c
            for c, d in summary.display_funds.items()
            if d.get("limit_applied") or d.get("unspent_reason")
        ]
        add(
            "execution_friction",
            "medium" if summary.metrics.get("fallback_used") else "low",
            affected or ["Cash"],
            False,
            {
                "unspent_amount": unspent,
                "unspent_reason": summary.cash["unspent_reason"],
                "pending_after": pending,
                "fallback_used": bool(summary.metrics.get("fallback_used")),
            },
        )

    if q_issues:
        add(
            "data_quality_gap",
            "medium" if len(q_issues) == len(risk_rows) else "low",
            [i["code"] for i in q_issues[:5]],
            False,
            {
                "affected_count": len(q_issues),
                "issues": q_issues[:5],
                "window_months": window_months,
            },
        )

    findings.sort(key=lambda x: _SEVERITY_RANK.get(x["severity"], 9))
    return findings[:6]


def build_unspent_breakdown(
    decision_input: DecisionInput,
    result: DecisionResult,
    summary: RecommendationSummary,
) -> dict[str, Any]:
    diag = result.execution_plan.allocation_diagnostics or {}
    return {
        **{
            k: summary.cash[k]
            for k in (
                "unspent_amount",
                "unspent_destination",
                "unspent_reason",
                "recheck_condition",
                "cash_after",
                "minimum_cash_reserve",
                "cash_reserve_shortfall",
            )
        },
        "min_purchase_amount": decision_input.execution_context.min_purchase_amount,
        "pending_after": summary.settlement["pending_after"],
        "settlement_condition": summary.settlement["condition"],
        "conditional_buys_after_settlement": summary.settlement[
            "conditional_buys_after_settlement"
        ],
        "substitute_purchases": diag.get("substitute_purchases") or {},
        "limited_assets": [
            {
                "code": c,
                "monthly_buy_limit": d.get("monthly_buy_limit"),
                "gross_buy": d.get("gross_buy"),
                "gap": d.get("gap"),
                "limit_applied": bool(d.get("limit_applied")),
                "unspent_reason": d.get("unspent_reason"),
            }
            for c, d in summary.display_funds.items()
            if d.get("limit_applied") or d.get("unspent_reason")
        ],
    }


def scan_portfolio_risks(
    decision_input: DecisionInput,
    result: DecisionResult,
    summary: RecommendationSummary,
    *,
    window_months: int = 12,
    asset_categories: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    findings = _risk_findings(
        decision_input,
        summary,
        window_months=window_months,
        asset_categories=asset_categories,
    )
    reb = summary.metrics.get("rebalancing") or {}
    return {
        "window_months": window_months,
        "top_hidden_risk": findings[0] if findings else None,
        "risk_findings": findings,
        "unspent_breakdown": build_unspent_breakdown(decision_input, result, summary),
        "rebalancing": {
            "status": reb.get("status"),
            "policy_decision": reb.get("policy_decision"),
        },
    }
