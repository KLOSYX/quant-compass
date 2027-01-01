"""Core HTTP routes: analysis, history, fills, proxies, and recommendation/backtest registration."""

from dataclasses import asdict
from datetime import timedelta, timezone
import sqlite3
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query
import pandas as pd

from api.guards import http_route
from api.models import (
    ActualFillRequest,
    AnalysisRequest,
    FundNamesRequest,
    ProxySearchRequest,
)
from api.recommendation_routes import (
    get_current_recommendation,
    run_strategy_backtests,
)
from core.audit import default_audit_store
from core.backtest import (
    backtest_fixed_target,
    simulate_strategy_frontier,
    validate_strategy_params,
)
from core.data import (
    estimation_total_return_nav,
    get_fund_data,
    get_fund_names,
    prepare_nav_for_analysis,
)
from core.domain import (
    asset_return_verified,
    calculate_exposure_metrics,
    normalize_asset_categories,
)
from core.execution_optimizer import (
    build_execution_covariance,
    normalize_substitute_for,
    strategic_fund_codes,
)
from core.frontier import (
    append_frontier_stability_warnings,
    calculate_efficient_frontier,
    calculate_frontier_walk_forward_metrics,
    evaluate_covariance_shrinkage_ablation,
    select_recommended_frontier_point as _select_recommended_frontier_point,
)
from core.history_proxy import (
    align_research_opening_month,
    build_history_window_summary,
    search_proxies,
)
from core.offline_etf import get_offline_etf_metadata, search_offline_etfs
from core.risk import (
    append_fee_warnings,
    calculate_asset_diagnostics,
    decompose_selected_weights,
    normalize_risky_weights,
)
from core.target_candidates import (
    build_target_candidates,
    calculate_candidate_risk_audit,
    detect_duplicate_exposures,
)
from core.walk_forward import evaluate_executable_walk_forward

__all__ = [
    "backtest_fixed_target",
    "build_execution_covariance",
    "evaluate_executable_walk_forward",
    "router",
]

router = APIRouter()
router.post("/current_recommendation")(get_current_recommendation)
router.post("/backtest_strategies")(run_strategy_backtests)

_CONSTRAINT_FIELDS = (
    "estimation_window",
    "enable_cvar_constraint",
    "cvar_confidence",
    "cvar_limit",
    "enable_drawdown_constraint",
    "max_drawdown_limit",
    "risk_horizon_days",
)


def policy_inputs(request):
    return {
        "carry_cash": request.carry_cash,
        "carry_confirmed": request.carry_confirmed,
        "pending_sale_proceeds": request.pending_sale_proceeds
        + request.pending_investment_proceeds
        + request.pending_reserve_proceeds,
        "pending_reserve_proceeds": request.pending_sale_proceeds
        + request.pending_reserve_proceeds,
        "estimation_window": request.estimation_window,
        "risk_free_rate": request.risk_free_rate,
    }


def simulation_inputs(request):
    return {
        **policy_inputs(request),
        "authorize_next": request.authorize_settled_next_period,
        "pending_sell_amounts": request.pending_sell_amounts,
    }


def _shanghai_tz():
    try:
        return ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=8))


def _benchmark_rate(request) -> float:
    explicit = getattr(request, "benchmark_rate", None)
    return float(explicit if explicit is not None else (request.risk_free_rate or 0.0))


def _alloc_method(substitute_for: dict[str, str]) -> str:
    return (
        "constrained_tracking"
        if any(str(p or "").strip() for p in substitute_for.values())
        else "proportional_gap"
    )


def _universe(request, *, include_rf: bool = False) -> list[str]:
    has_rf = include_rf or request.risk_free_rate is not None
    return list(dict.fromkeys([*request.fund_codes, *(["RiskFree"] if has_rf else [])]))


def _prepare_nav(frame: pd.DataFrame, request) -> pd.DataFrame:
    return prepare_nav_for_analysis(
        frame,
        request.fund_fees,
        apply_fund_fees_to_history=request.apply_fund_fees_to_history,
    )


def _strategy_constraint_kwargs(request) -> dict:
    return {k: getattr(request, k) for k in _CONSTRAINT_FIELDS}


def _validate_request(request) -> None:
    validate_strategy_params(
        strategy_mode=request.strategy_mode,
        minimum_cash_reserve=request.minimum_cash_reserve,
        **_strategy_constraint_kwargs(request),
    )


def _reject_implicit_legacy_risk_free(*, weights, holdings, risk_free_rate) -> None:
    if risk_free_rate is not None and risk_free_rate <= -1:
        raise HTTPException(
            status_code=400, detail="risk_free_rate must be greater than -1"
        )
    if (
        float(holdings.get("RiskFree", 0.0)) > 1e-12
        and float(weights.get("RiskFree", 0.0)) <= 1e-12
        and risk_free_rate is None
    ):
        raise HTTPException(
            status_code=400,
            detail="检测到旧版合成资产 RiskFree 持仓。请删除该旧持仓，并使用实际货币基金代码。",
        )


def _append_history_warnings(warnings, window):
    if window["needs_attention"]:
        codes = ", ".join(f["code"] for f in window["limiting_funds"])
        msg = f"共同历史样本为 {window['common_months']} 个月。"
        if codes:
            msg += f"受 {codes} 的可用历史限制，窗口缩短 {window['truncated_months']} 个月。"
        warnings.append(msg)
    if window["has_proxied_history"]:
        warnings.append(
            "成立前区间使用事后重叠期验证的代理历史，包括滚动回测；该区间属于模拟历史。"
        )


def _load_research_data(request, anchors, *, append_warnings=True, account_codes=None):
    if unknown := request.history_proxies.keys() - set(request.fund_codes):
        raise ValueError(
            "history_proxies contains codes outside fund_codes: "
            + ", ".join(sorted(unknown))
        )
    opts = {}
    if request.history_proxies:
        opts["history_proxies"] = {
            c: s.model_dump() for c, s in request.history_proxies.items()
        }
    if set(request.fund_codes) - set(anchors):
        opts["align_codes"] = anchors
    frame, names, warnings = get_fund_data(
        request.fund_codes,
        request.start_date,
        request.end_date,
        request.risk_free_rate,
        **opts,
    )
    align_research_opening_month(frame)
    window = build_history_window_summary(
        frame,
        names,
        request.start_date,
        request.end_date,
        anchors,
        request.asset_categories,
        account_codes=account_codes,
    )
    if append_warnings:
        _append_history_warnings(warnings, window)
    return frame, names, warnings, window


def _shared_sim_kwargs(request, asset_categories, daily_nav) -> dict:
    return {
        "minimum_cash_reserve": request.minimum_cash_reserve,
        "fund_investment_limits": request.fund_investment_limits,
        "asset_categories": asset_categories,
        "daily_nav": daily_nav,
        "substitute_for": request.substitute_for,
        "execution_allocation_method": _alloc_method(request.substitute_for),
        "planning_period_days": request.planning_period_days,
        "planned_purchase_days": request.planned_purchase_days,
        "rebalance_band": request.rebalance_band,
    }


@router.get("/offline_etfs")
def offline_etfs(q: str = "", limit: int = Query(20, ge=1, le=100)):
    return {
        "catalog": get_offline_etf_metadata(),
        "items": search_offline_etfs(q, limit),
    }


@router.post("/history_proxy_search")
def history_proxy_search(request: ProxySearchRequest):
    return search_proxies(**request.model_dump())


@router.post("/fund_names")
async def resolve_fund_names(request: FundNamesRequest):
    return {"fund_names": get_fund_names(request.fund_codes)}


@router.post("/actual_fills")
async def record_actual_fill(request: ActualFillRequest):
    try:
        with default_audit_store() as store:
            store.save_actual_fill(
                request.decision_hash,
                {"fills": request.fills, "fees": request.fees},
                request.filled_at,
            )
    except sqlite3.IntegrityError:
        raise HTTPException(
            status_code=404, detail=f"Unknown decision_hash: {request.decision_hash}"
        ) from None
    return {"status": "recorded", "decision_hash": request.decision_hash}


@router.post("/check_history")
@http_route
async def check_history(request: AnalysisRequest):
    if not request.fund_codes and request.risk_free_rate is None:
        raise HTTPException(
            status_code=400, detail="请至少选择一只基金或添加无风险资产。"
        )
    _, fund_names, _, history_window = _load_research_data(
        request,
        strategic_fund_codes(_universe(request), request.substitute_for),
        append_warnings=False,
    )
    return {"fund_names": fund_names, "history_window": history_window}


@router.post("/analyze")
@http_route
async def analyze_portfolio(request: AnalysisRequest):
    if not request.fund_codes and request.risk_free_rate is None:
        raise HTTPException(
            status_code=400, detail="请至少选择一只基金或添加无风险资产。"
        )
    _validate_request(request)
    strategic = strategic_fund_codes(_universe(request), request.substitute_for)
    fund_df, fund_names, warnings, history_window = _load_research_data(
        request, strategic
    )
    daily_nav = fund_df.attrs.get("daily_nav")
    append_fee_warnings(
        warnings,
        request.fund_fees,
        apply_fund_fees_to_history=request.apply_fund_fees_to_history,
    )
    columns = list(fund_df.columns)
    norm_sub = normalize_substitute_for(columns, request.substitute_for)
    strategic_codes = strategic_fund_codes(columns, norm_sub)
    quality = fund_df.attrs.get("return_quality")
    unverified = {
        c
        for c in columns
        if quality is not None and not asset_return_verified(quality, c)
    }
    blocked, unverified_subs = (
        sorted(unverified & set(strategic_codes)),
        sorted(unverified & set(norm_sub)),
    )
    observed = fund_df.attrs.get("monthly_total_return", fund_df).reindex(
        index=fund_df.index, columns=strategic_codes
    )
    if unverified_subs:
        warnings.append(
            "以下替代标的的总收益未经完整核验；战略候选仅使用主标的："
            + ", ".join(unverified_subs)
        )
    if request.target_weights is not None:
        decompose_selected_weights(request.target_weights, columns)
    insufficient = len(observed.dropna()) < 3 and any(
        c != "RiskFree" for c in strategic_codes
    )
    categories = normalize_asset_categories(columns, request.asset_categories)
    base_resp = {
        "target_candidates": None,
        "history_window": history_window,
        "duplicate_exposure_warnings": [],
        "efficient_frontier": [],
        "strategy_frontier": [],
        "recommended_point_index": None,
        "recommended_point_selection": None,
        "fund_names": fund_names,
        "asset_categories": categories,
        "substitute_for": norm_sub,
        "asset_diagnostics": None,
        "covariance_ablation": None,
        "backtest_period": {
            "start_date": fund_df.index.min().strftime("%Y-%m-%d"),
            "end_date": fund_df.index.max().strftime("%Y-%m-%d"),
        },
        "warnings": warnings,
    }
    if (blocked and not request.allow_partial_return_data_for_research) or insufficient:
        weights = (
            request.target_weights
            if request.target_weights is not None
            else dict.fromkeys(strategic_codes, 1.0 / len(strategic_codes))
        )
        msg = (
            (
                "完整月度净值观测不足3期，无法估计组合协方差"
                if insufficient
                else "以下基金的总收益数据尚未通过核验：" + ", ".join(blocked)
            )
            + "。已暂停前沿和历史绩效估计；"
            + (
                "沿用上次选定目标。"
                if request.target_weights is not None
                else "暂无已选目标，提供所选主标的等权备用配置，供本月执行前复核。"
            )
            + "该配置不代表收益或风险最优，仍可按真实持仓、现金底线和限额生成月度资金安排。"
        )
        return {
            **base_resp,
            "analysis_status": "target_only_fallback",
            "fallback_message": msg,
            "fallback_target": {
                "weights": weights,
                "risk": None,
                "return": None,
                "target_source": "previous_selection"
                if request.target_weights is not None
                else "equal_weight_fallback",
            },
            "return_quality": {c: asdict(it) for c, it in (quality or {}).items()},
            "blocked_fund_codes": blocked,
            "warnings": [*warnings, msg],
        }
    if blocked:
        warnings.append(
            "降级研究结果：以下主标的总收益未经完整核验：" + ", ".join(blocked)
        )
    economic_nav, _ = estimation_total_return_nav(
        fund_df,
        allow_degraded_research=request.allow_partial_return_data_for_research,
        required_codes=strategic,
    )
    warnings.append(
        "前沿使用各标的自身历史总收益均值，未进行跨类别均值收缩；纵轴是历史算术年化统计，不是未来收益预测。低波动参考点须确认后才成为长期目标；模型未对集中度、信用或流动性偏好作隐含优化。"
    )
    strategic_nav = _prepare_nav(
        pd.DataFrame(economic_nav[strategic_codes].dropna(), copy=False), request
    )
    nav_adjusted = strategic_nav.reindex(columns=columns)
    append_frontier_stability_warnings(warnings, strategic_nav, request.fund_fees)
    frontier_pts = calculate_efficient_frontier(strategic_nav, request.fund_fees)
    bench = _benchmark_rate(request)
    wf_metrics = calculate_frontier_walk_forward_metrics(
        strategic_nav,
        request.fund_fees,
        cvar_confidence=request.cvar_confidence,
        annual_risk_free_rate=bench,
    )
    for pt, met in zip(frontier_pts, wf_metrics):
        pt.update(
            met,
            effective_risky_weights=normalize_risky_weights(
                pt["weights"], columns
            ).to_dict(),
            category_weights=calculate_exposure_metrics(
                pt["weights"], total_wealth=1.0, asset_categories=categories
            )["category_values"],
            risk_audit=calculate_candidate_risk_audit(
                pt["weights"], nav_adjusted, categories, fund_names
            ),
        )
    if rej := max(
        (p.get("rejected_frontier_points", 0) for p in frontier_pts), default=0
    ):
        warnings.append(
            f"{rej} 个前沿候选未通过数值最优性验证，已排除；图中仅展示通过验证的点。"
        )
    rec_idx, rec_sel = _select_recommended_frontier_point(
        frontier_pts,
        maximum_drawdown=request.max_drawdown_limit,
        cvar_enabled=request.enable_cvar_constraint,
        maximum_cvar_loss=request.cvar_limit,
    )
    rec_sel.update(cvar_confidence=request.cvar_confidence, annual_risk_free_rate=bench)
    if rec_sel["fallback_used"]:
        warnings.append(
            "前沿数值求解未通过最优性验证，展示可行备用配置供确认，不宣称它是最优目标。"
        )

    strat_pts, replay_nav = [], None
    if request.include_strategy_frontier:
        if unverified_subs and not request.allow_partial_return_data_for_research:
            warnings.append("策略回放涉及总收益未经核验的替代标的，暂不可用。")
        elif not norm_sub:
            replay_nav = strategic_nav
        elif (common_h := economic_nav.dropna()).empty:
            warnings.append("没有所有执行标的均有净值的共同月份，策略回放暂不可用。")
        else:
            replay_nav = _prepare_nav(pd.DataFrame(common_h, copy=False), request)
    if replay_nav is not None:
        strat_pts = simulate_strategy_frontier(
            frontier_pts,
            replay_nav,
            request.fund_fees,
            replay_nav.index[0],
            replay_nav.index[-1],
            request.risk_free_rate,
            buy_fee=request.buy_fee,
            sell_fee=request.sell_fee,
            strategy_mode=request.strategy_mode,
            initial_lump_sum=0.0
            if request.initial_lump_sum is None
            else request.initial_lump_sum,
            monthly_investment=1000.0
            if request.monthly_investment is None
            else request.monthly_investment,
            rebalance_enabled=request.rebalance_enabled,
            rebalance_trim_mode=request.rebalance_trim_mode,
            **_strategy_constraint_kwargs(request),
            **_shared_sim_kwargs(request, categories, daily_nav),
        )
    return {
        **base_resp,
        "target_candidates": build_target_candidates(
            nav_adjusted,
            categories,
            norm_sub,
            fund_names,
            frontier_pts[0],
            annual_risk_free_rate=bench,
        ),
        "duplicate_exposure_warnings": detect_duplicate_exposures(
            nav_adjusted.pct_change(fill_method=None), norm_sub, fund_names
        ),
        "efficient_frontier": frontier_pts,
        "strategy_frontier": strat_pts,
        "recommended_point_index": rec_idx,
        "recommended_point_selection": rec_sel,
        "asset_diagnostics": calculate_asset_diagnostics(
            strategic_nav, fund_names, frontier_pts
        ),
        "covariance_ablation": evaluate_covariance_shrinkage_ablation(strategic_nav),
    }
