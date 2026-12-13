"""Deterministic portfolio hidden-risk scanning and unspent cash diagnostics."""

from __future__ import annotations

import math
from typing import Any, Mapping

import pandas as pd

from core.decision import DecisionInput, DecisionResult
from core.domain import NO_OBSERVATIONS_AT_CUTOFF
from core.portfolio_drift import (
    DRIFT_TOLERANCE,
    classify_drift_direction,
    compare_plan_drift,
    compute_plan_drift,
    extract_recorded_drift,
)
from core.recommendation_summary import RecommendationSummary
from core.risk import calculate_nav_max_drawdown

__all__ = [
    "DRIFT_TOLERANCE",
    "adjacent_daily_returns",
    "build_unspent_breakdown",
    "classify_drift_direction",
    "compare_plan_drift",
    "compute_plan_drift",
    "extract_recorded_drift",
    "scan_portfolio_risks",
    "verified_total_return_series",
]

HIGH_CORRELATION_THRESHOLD = 0.80
SINGLE_ASSET_CONCENTRATION_THRESHOLD = 0.40
CATEGORY_CONCENTRATION_THRESHOLD = 0.65
TOP2_CONCENTRATION_THRESHOLD = 0.75
MIN_CORR_WEIGHT = 0.05
_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}


def verified_total_return_series(
    decision_input: DecisionInput, code: str
) -> tuple[pd.Series | None, str | None]:
    snapshot = decision_input.market_snapshot
    item = snapshot.total_return_series.get(code)
    if item is None:
        return None, "no_saved_series"
    if snapshot.source == item.source == "akshare:eastmoney":
        return None, "observation_dates_unverified"
    quality = snapshot.return_quality[code]
    if NO_OBSERVATIONS_AT_CUTOFF in quality.warnings:
        return None, NO_OBSERVATIONS_AT_CUTOFF
    if (
        quality.status not in {"verified", "reconciled"}
        or not quality.corporate_action_coverage_complete
    ):
        return None, "unverified_returns"
    if code == "RiskFree" and item.source in {
        "akshare:eastmoney",
        "caller-supplied",
        "missing-risk-free-placeholder",
    }:
        return None, "observed_risk_free_series_unavailable"
    series = item.values.copy()
    cutoff = decision_input.as_of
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
    adjacent = (days == 1) | ((days == 3) & (starts.weekday == 4) & (ends.weekday == 0))
    returns = pd.Series(
        series.pct_change(fill_method=None).iloc[1:].to_numpy(),
        index=pd.MultiIndex.from_arrays([starts, ends]),
    )
    return returns[adjacent]


def _window_slice(series: pd.Series, months: int) -> pd.Series | None:
    end = series.index[-1]
    start = end - pd.DateOffset(months=months)
    prior = series.loc[:start]
    if prior.empty:
        return None
    sliced = series.loc[prior.index[-1] : end]
    return sliced if len(sliced) >= 2 else None


def _risk_findings(
    decision_input: DecisionInput,
    result: DecisionResult,
    summary: RecommendationSummary,
    *,
    window_months: int,
    asset_categories: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    shortfall = float(summary.cash["cash_reserve_shortfall"] or 0.0)
    if shortfall > 0.01:
        findings.append(
            {
                "kind": "cash_reserve_shortfall",
                "severity": "high",
                "affected_codes": ["Cash"],
                "is_historical_estimate": False,
                "evidence": {
                    "cash_reserve_shortfall": shortfall,
                    "cash_after": summary.cash["cash_after"],
                    "minimum_cash_reserve": summary.cash["minimum_cash_reserve"],
                },
            }
        )

    risk_rows = [
        row
        for row in summary.rows.values()
        if row["bucket"] == "Risk" and row["executable_weight"] > 1e-6
    ]
    risk_rows.sort(key=lambda row: -row["executable_weight"])

    verified: dict[str, pd.Series] = {}
    daily_returns: dict[str, pd.Series] = {}
    quality_issues: list[dict[str, Any]] = []
    for row in risk_rows:
        code = row["code"]
        series, reason = verified_total_return_series(decision_input, code)
        if reason is not None or series is None:
            quality_issues.append({"code": code, "reason": reason})
            continue
        sliced = _window_slice(series, window_months)
        if sliced is None:
            quality_issues.append(
                {
                    "code": code,
                    "reason": "insufficient_history",
                    "window_months": window_months,
                }
            )
            continue
        verified[code] = sliced
        returns = adjacent_daily_returns(sliced)
        if len(returns) >= 2:
            daily_returns[code] = returns

    best_pair = None
    corr_candidates = [
        row for row in risk_rows if row["executable_weight"] >= MIN_CORR_WEIGHT
    ]
    for i, left in enumerate(corr_candidates):
        left_ret = daily_returns.get(left["code"])
        if left_ret is None:
            continue
        for right in corr_candidates[i + 1 :]:
            right_ret = daily_returns.get(right["code"])
            if right_ret is None:
                continue
            aligned = pd.concat([left_ret, right_ret], axis=1, join="inner").dropna()
            if len(aligned) < 5 or (aligned.nunique() < 2).any():
                continue
            corr = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
            if math.isfinite(corr) and corr >= HIGH_CORRELATION_THRESHOLD:
                combined_weight = left["executable_weight"] + right["executable_weight"]
                score = corr * combined_weight
                if best_pair is None or score > best_pair[0]:
                    best_pair = (
                        score,
                        left,
                        right,
                        corr,
                        len(aligned),
                        combined_weight,
                    )
    if best_pair is not None:
        _, left, right, corr, obs_count, combined_weight = best_pair
        findings.append(
            {
                "kind": "high_correlation_overlap",
                "severity": "high" if combined_weight >= 0.40 else "medium",
                "affected_codes": [left["code"], right["code"]],
                "is_historical_estimate": True,
                "evidence": {
                    "correlation": round(corr, 4),
                    "combined_projected_weight": round(combined_weight, 4),
                    "window_months": window_months,
                    "joint_observations": obs_count,
                },
            }
        )

    if (
        risk_rows
        and risk_rows[0]["executable_weight"] >= SINGLE_ASSET_CONCENTRATION_THRESHOLD
    ):
        top = risk_rows[0]
        findings.append(
            {
                "kind": "concentration_risk",
                "severity": "high" if top["executable_weight"] >= 0.55 else "medium",
                "affected_codes": [top["code"]],
                "is_historical_estimate": False,
                "evidence": {
                    "basis": "single_asset",
                    "projected_weight": round(top["executable_weight"], 4),
                },
            }
        )
    else:
        cat_exposures = {
            cat: val
            for cat, val in summary.deviations["projected_category_exposures"].items()
            if cat not in {"cash_equivalent", "money_market"}
        }
        top_cat = max(cat_exposures.items(), key=lambda item: item[1], default=None)
        if top_cat and top_cat[1] >= CATEGORY_CONCENTRATION_THRESHOLD:
            cat_map = asset_categories or {}
            cat_codes = [
                r["code"]
                for r in risk_rows
                if cat_map.get(r["code"], "other") == top_cat[0]
            ]
            findings.append(
                {
                    "kind": "concentration_risk",
                    "severity": "medium",
                    "affected_codes": (cat_codes or [r["code"] for r in risk_rows])[:5],
                    "is_historical_estimate": False,
                    "evidence": {
                        "basis": "category",
                        "category": top_cat[0],
                        "projected_exposure": round(float(top_cat[1]), 4),
                    },
                }
            )
        elif (
            len(risk_rows) >= 2
            and risk_rows[0]["executable_weight"] + risk_rows[1]["executable_weight"]
            >= TOP2_CONCENTRATION_THRESHOLD
        ):
            combined = (
                risk_rows[0]["executable_weight"] + risk_rows[1]["executable_weight"]
            )
            findings.append(
                {
                    "kind": "concentration_risk",
                    "severity": "medium",
                    "affected_codes": [risk_rows[0]["code"], risk_rows[1]["code"]],
                    "is_historical_estimate": False,
                    "evidence": {
                        "basis": "top2_assets",
                        "combined_projected_weight": round(combined, 4),
                    },
                }
            )

    hotspot = None
    for row in risk_rows:
        code = row["code"]
        sliced = verified.get(code)
        returns = daily_returns.get(code)
        if sliced is None or returns is None:
            continue
        dd = float(calculate_nav_max_drawdown(sliced))
        vol = float(returns.std(ddof=1) * math.sqrt(252))
        if not (math.isfinite(dd) and math.isfinite(vol)):
            continue
        risk_share = row["executable_weight"] * max(abs(dd), vol)
        if hotspot is None or risk_share > hotspot[0]:
            hotspot = (risk_share, row, dd, vol, sliced.index[-1].date().isoformat())
    if hotspot is not None:
        _, row, dd, vol, as_of_date = hotspot
        findings.append(
            {
                "kind": "volatility_drawdown_hotspot",
                "severity": "medium" if abs(dd) >= 0.15 or vol >= 0.20 else "low",
                "affected_codes": [row["code"]],
                "is_historical_estimate": True,
                "evidence": {
                    "projected_weight": round(row["executable_weight"], 4),
                    "max_drawdown": round(dd, 4),
                    "annualized_volatility": round(vol, 4),
                    "window_months": window_months,
                    "as_of": as_of_date,
                },
            }
        )

    unspent = float(summary.cash["unspent_amount"] or 0.0)
    pending = float(summary.settlement["pending_after"] or 0.0)
    if unspent > 0.01 or pending > 0.01 or summary.metrics.get("fallback_used"):
        affected = [
            code
            for code, display in summary.display_funds.items()
            if display.get("limit_applied") or display.get("unspent_reason")
        ]
        findings.append(
            {
                "kind": "execution_friction",
                "severity": "medium" if summary.metrics.get("fallback_used") else "low",
                "affected_codes": affected or ["Cash"],
                "is_historical_estimate": False,
                "evidence": {
                    "unspent_amount": unspent,
                    "unspent_reason": summary.cash["unspent_reason"],
                    "pending_after": pending,
                    "fallback_used": bool(summary.metrics.get("fallback_used")),
                },
            }
        )

    if quality_issues:
        findings.append(
            {
                "kind": "data_quality_gap",
                "severity": "medium"
                if len(quality_issues) == len(risk_rows)
                else "low",
                "affected_codes": [item["code"] for item in quality_issues[:5]],
                "is_historical_estimate": False,
                "evidence": {
                    "affected_count": len(quality_issues),
                    "issues": quality_issues[:5],
                    "window_months": window_months,
                },
            }
        )

    findings.sort(key=lambda item: _SEVERITY_RANK.get(item["severity"], 9))
    return findings[:6]


def build_unspent_breakdown(
    decision_input: DecisionInput,
    result: DecisionResult,
    summary: RecommendationSummary,
) -> dict[str, Any]:
    """Summarize why funds remained in Cash / PendingCash and when to recheck."""
    diagnostics = result.execution_plan.allocation_diagnostics or {}
    limited_assets = []
    for code, display in summary.display_funds.items():
        if display.get("limit_applied") or display.get("unspent_reason"):
            limited_assets.append(
                {
                    "code": code,
                    "monthly_buy_limit": display.get("monthly_buy_limit"),
                    "gross_buy": display.get("gross_buy"),
                    "gap": display.get("gap"),
                    "limit_applied": bool(display.get("limit_applied")),
                    "unspent_reason": display.get("unspent_reason"),
                }
            )
    return {
        "unspent_amount": summary.cash["unspent_amount"],
        "unspent_destination": summary.cash["unspent_destination"],
        "unspent_reason": summary.cash["unspent_reason"],
        "recheck_condition": summary.cash["recheck_condition"],
        "min_purchase_amount": decision_input.execution_context.min_purchase_amount,
        "cash_after": summary.cash["cash_after"],
        "minimum_cash_reserve": summary.cash["minimum_cash_reserve"],
        "cash_reserve_shortfall": summary.cash["cash_reserve_shortfall"],
        "pending_after": summary.settlement["pending_after"],
        "settlement_condition": summary.settlement["condition"],
        "conditional_buys_after_settlement": summary.settlement[
            "conditional_buys_after_settlement"
        ],
        "substitute_purchases": diagnostics.get("substitute_purchases") or {},
        "limited_assets": limited_assets,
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
        result,
        summary,
        window_months=window_months,
        asset_categories=asset_categories,
    )
    rebalancing = summary.metrics.get("rebalancing") or {}
    return {
        "window_months": window_months,
        "top_hidden_risk": findings[0] if findings else None,
        "risk_findings": findings,
        "unspent_breakdown": build_unspent_breakdown(decision_input, result, summary),
        "rebalancing": {
            "status": rebalancing.get("status"),
            "policy_decision": rebalancing.get("policy_decision"),
        },
    }
