"""Current monthly recommendation route handler (delegates monkeypatched providers to api.routes)."""

from fastapi import HTTPException
import pandas as pd

from api.guards import http_route
from api.models import CurrentRecommendationRequest, StrategyBacktestRequest
from api.presentation import recommendation_response_fields
from core.data import ensure_risk_free_column
from core.decision import (
    DecisionInput,
    ExecutionContext,
    PortfolioState,
    StrategySpec,
    decide,
    is_inert_asset,
)
from core.domain import (
    ReturnQuality,
    SubstitutionGroup,
    asset_return_verified,
    normalize_asset_categories,
    required_return_quality,
)
from core.execution_optimizer import strategic_fund_codes
from core.history_proxy import (
    apply_replay_window_to_summary,
    build_history_window_summary,
)
from core.nav_reconcile import ensure_snapshot_columns
from core.recommendation_summary import summarize_recommendation
from core.risk import (
    build_reference_basket,
    decompose_selected_weights,
    estimate_account_risk,
    validate_initial_holdings,
)

_RESULT_ATTRS = (
    "strategy_policy_id",
    "strategy_spec_hash",
    "market_snapshot_hash",
    "portfolio_state_hash",
    "decision_engine_version",
    "solver_version",
    "constraint_residuals",
    "decision_readiness",
)


@http_route
async def get_current_recommendation(request: CurrentRecommendationRequest):
    from api import routes

    routes._reject_implicit_legacy_risk_free(
        weights=request.weights,
        holdings=request.current_holdings,
        risk_free_rate=request.risk_free_rate,
    )
    routes._validate_request(request)
    end_d = routes.pd.Timestamp.now(tz="UTC").tz_convert(routes._shanghai_tz()).date()
    start_d = (routes.pd.Timestamp(end_d) - routes.pd.DateOffset(years=10)).date()
    has_rf_req = (
        request.risk_free_rate is not None
        or request.current_holdings.get("RiskFree", 0) > 0
        or request.weights.get("RiskFree", 0) > 0
    )
    universe = routes._universe(request, include_rf=has_rf_req)
    decompose_selected_weights(request.weights, universe)

    exit_set = {str(c) for c in request.exit_fund_codes}
    align_codes = [c for c in request.fund_codes if c not in exit_set]
    data_unavailable = False
    try:
        kw = (
            {"align_codes": align_codes}
            if align_codes != list(request.fund_codes)
            else {}
        )
        fund_df, fund_names, data_warnings = routes.get_fund_data(
            request.fund_codes, start_d, end_d, request.risk_free_rate, **kw
        )
    except (HTTPException, ValueError, RuntimeError, OSError) as exc:
        data_unavailable = True
        fund_df = pd.DataFrame(
            1.0, index=[routes.pd.Timestamp(end_d)], columns=universe
        )
        fund_names = {c: c for c in universe}
        data_warnings = [
            "行情不可用；按已确认目标安排资金，未使用行情预测：" + str(exc)
        ]
        fund_df.attrs["return_quality"] = {
            c: ReturnQuality(status="partial", corporate_action_coverage_complete=False)
            for c in universe
        }

    data_quality = fund_df.attrs.get("return_quality", {})
    req_quality = required_return_quality(
        data_quality, exit_set, request.current_holdings, request.weights
    )
    daily_tr = fund_df.attrs.get("daily_total_return")
    daily_tr_obs = fund_df.attrs.get("daily_total_return_observed")
    had_rf = "RiskFree" in fund_df.columns
    fund_df, fund_names = ensure_risk_free_column(
        fund_df,
        fund_names,
        weights_dict=request.weights,
        holdings_dict=request.current_holdings,
    )
    rf_missing = (
        not had_rf and "RiskFree" in fund_df.columns and request.risk_free_rate is None
    )
    fallback = (
        data_unavailable
        or rf_missing
        or any(not asset_return_verified(req_quality, c) for c in req_quality)
    )
    categories = normalize_asset_categories(
        list(fund_df.columns), request.asset_categories
    )
    selected = decompose_selected_weights(request.weights, list(fund_df.columns))
    risky_w, base_risky = selected["risky_weights"], float(selected["base_risky_ratio"])

    if fallback:
        est_nav = fund_df.copy()
        if rf_missing:
            extra_w = "未提供无风险利率，本月按已确认目标安排资金；由于缺失 RiskFree 收益序列，执行后账户风险无法完整估计。"
        else:
            deg = sorted(
                c for c in req_quality if not asset_return_verified(req_quality, c)
            )
            suffix = f"（涉及基金：{', '.join(deg)}）" if deg else ""
            extra_w = f"收益证据不足{suffix}，本月沿用已确认目标，不依赖收益预测；补齐数据或下月更新时重算。"
        quality_warnings = [*data_warnings, extra_w]
    else:
        est_nav, quality_warnings = routes.estimation_total_return_nav(
            fund_df,
            required_codes=list(req_quality),
            allow_degraded_research=request.allow_partial_return_data_for_research,
        )

    adj_df = routes._prepare_nav(est_nav, request)
    pos_risky = risky_w[risky_w > 1e-12]
    ref_nav = (
        build_reference_basket(adj_df[pos_risky.index].dropna(), pos_risky)
        if base_risky > 0 and float(risky_w.sum()) > 0 and not pos_risky.empty
        else pd.Series(1.0, index=fund_df.index, dtype=float)
    )
    if ref_nav.empty:
        raise HTTPException(status_code=400, detail="Insufficient data for calculation")
    latest_nav = float(ref_nav.iloc[-1])
    current_ma = float(ref_nav.rolling(window=12, min_periods=1).mean().iloc[-1])

    if unknown_h := sorted(
        {
            c
            for c, v in request.current_holdings.items()
            if c != "RiskFree" and float(v) > 1e-12
        }
        - set(fund_df.columns)
    ):
        raise HTTPException(
            status_code=400,
            detail="current_holdings contain assets outside the current analysis universe: "
            + ", ".join(unknown_h),
        )

    eq_holdings = {k: v for k, v in request.current_holdings.items() if k != "RiskFree"}
    as_of = routes.pd.Timestamp.now(tz="UTC")
    unique_codes = list(dict.fromkeys(request.fund_codes))
    snapshot = ensure_snapshot_columns(
        fund_df.attrs.get("market_snapshot"),
        fund_df,
        data_quality,
        as_of,
        data_unavailable=data_unavailable,
        risk_free_return_missing=rf_missing,
    )

    grouped_subs: dict[str, list[str]] = {}
    for s, p in request.substitute_for.items():
        if p:
            grouped_subs.setdefault(p, []).append(s)

    def verified_code(c: str) -> bool:
        srcs = [q for q in (snapshot.return_quality, data_quality) if c in q]
        return bool(srcs) and all(asset_return_verified(q, c) for q in srcs)

    unverified_subs = {
        s
        for s, p in request.substitute_for.items()
        if p and not (verified_code(s) and verified_code(p))
    }
    active_cov = [
        c
        for c in unique_codes
        if not is_inert_asset(
            c,
            holdings=eq_holdings,
            weights=request.weights,
            exit_set=exit_set,
            unverified_subs=unverified_subs,
            pending_sell_amounts=request.pending_sell_amounts,
            redemption_limits=request.redemption_limits,
        )
    ]
    cov_ok = (
        not data_unavailable
        and bool(active_cov)
        and all(verified_code(c) for c in active_cov)
    )
    exec_cov = None
    if cov_ok:
        cov_src = adj_df
        if (
            fallback
            and isinstance(
                mtr := fund_df.attrs.get("monthly_total_return"), pd.DataFrame
            )
            and set(active_cov) <= set(mtr.columns)
            and not (
                aligned := mtr.reindex(index=fund_df.index, columns=active_cov).dropna()
            ).empty
        ):
            cov_src = routes._prepare_nav(aligned, request)
        exec_cov = routes.build_execution_covariance(
            cov_src, active_cov, estimation_window=request.estimation_window
        )
    if grouped_subs and (not cov_ok or bool(unverified_subs - exit_set)):
        quality_warnings = [
            *quality_warnings,
            "相关基金收益数据不完整，本次不启用替代基金协方差承接；仅按已确认目标输出可独立核实的交易和现金安排。",
        ]

    di = DecisionInput(
        as_of=as_of,
        portfolio_state=PortfolioState(
            holdings={
                **eq_holdings,
                "RiskFree": request.current_holdings.get("RiskFree", 0.0),
            },
            cash=request.current_cash,
        ),
        market_snapshot=snapshot,
        strategy_spec=StrategySpec(
            policy_id=f"fixed-weight:{request.strategy_mode}:v2",
            target_weights=request.weights,
        ),
        execution_context=ExecutionContext(
            **routes.policy_inputs(request),
            **{
                k: getattr(request, k)
                for k in (
                    "monthly_budget",
                    "rebalance_enabled",
                    "rebalance_band",
                    "rebalance_trim_mode",
                    "available_existing_cash",
                    "pending_sell_amounts",
                    "redemption_limits",
                    "minimum_cash_reserve",
                    "reuse_settled_sale_proceeds",
                    "planning_period_days",
                    "planned_purchase_days",
                    "min_purchase_amount",
                    "amount_step",
                )
            },
            planned_purchase_dates=tuple(request.planned_purchase_dates),
            business_date=as_of.tz_convert(routes._shanghai_tz()).date(),
            buy_fees=request.buy_fee,
            sell_fees=request.sell_fee,
            investment_limits=request.fund_investment_limits,
            substitution_groups=tuple(
                SubstitutionGroup(f"primary:{p}", p, tuple(subs))
                for p, subs in sorted(grouped_subs.items())
            ),
            allow_sales=bool(request.exit_fund_codes),
            exit_fund_codes=tuple(request.exit_fund_codes),
            allocation_method=routes._alloc_method(request.substitute_for),
            execution_covariance=exec_cov,
        ),
    )
    res = decide(di)
    proj_rf = "RiskFree" in fund_df.columns
    summary = summarize_recommendation(
        di, res, unique_codes, project_risk_free=proj_rf, asset_categories=categories
    )
    with routes.default_audit_store() as store:
        store.save_snapshot(snapshot, as_of)
        decision_hash = store.save_decision(
            di, res, as_of, unique_fund_codes=unique_codes, project_risk_free=proj_rf
        )
    held_after = [c for c, v in summary.projected_assets.items() if v > 1e-9]
    risk_verified = (
        not data_unavailable
        and bool(held_after)
        and not (rf_missing and "RiskFree" in held_after)
        and all(verified_code(c) for c in held_after)
    )
    proj_risk = estimate_account_risk(
        daily_tr_obs if daily_tr_obs is not None else daily_tr,
        summary.projected_assets,
        summary.cash["projected_total_wealth"],
        confidence=request.cvar_confidence,
        horizon=request.risk_horizon_days,
        data_verified=risk_verified,
    )
    fee_warn = (
        [
            "历史信号已按输入管理费额外扣减；若原始净值已是费后净值，这会偏保守。"
            if request.apply_fund_fees_to_history
            else "历史信号未额外扣减管理费，以避免对基金单位净值重复扣费。"
        ]
        if any(abs(f) > 1e-12 for f in request.fund_fees.values())
        else []
    )
    return {
        **recommendation_response_fields(res, summary, fund_names),
        **{k: getattr(res, k) for k in _RESULT_ATTRS},
        "projected_account_risk": proj_risk,
        "market_signal": "neutral",
        "allocation_signal": "neutral",
        "base_non_riskfree_fund_ratio": base_risky,
        "base_safe_sleeve_ratio": float(selected["base_risk_free_ratio"]),
        "asset_categories": categories,
        "latest_nav": None if data_unavailable else latest_nav,
        "fallback_used": fallback,
        "ma_value": None if data_unavailable else current_ma,
        "current_price": None if data_unavailable else latest_nav,
        "strategy_mode": request.strategy_mode,
        "decision_hash": decision_hash,
        "signal_cutoff": str(res.signal_cutoff),
        "optimizer_info": {
            "policy": "fixed_weight",
            "risk_estimate_basis": "projected_account_frozen_exposures",
            "cvar_preference_exceeded": bool(
                request.enable_cvar_constraint
                and proj_risk.get("cvar_loss") is not None
                and proj_risk["cvar_loss"] > request.cvar_limit
            ),
            "drawdown_preference_exceeded": bool(
                request.enable_drawdown_constraint
                and proj_risk.get("max_drawdown") is not None
                and proj_risk["max_drawdown"] > request.max_drawdown_limit
            ),
        },
        "effective_risky_weights": risky_w.to_dict(),
        "warnings": quality_warnings + fee_warn,
        "fund_names": fund_names,
    }


@http_route
async def run_strategy_backtests(request: StrategyBacktestRequest):
    from api import routes

    routes._reject_implicit_legacy_risk_free(
        weights=request.weights,
        holdings=request.initial_holdings,
        risk_free_rate=request.risk_free_rate,
    )
    routes._validate_request(request)
    exit_set = {str(c) for c in request.exit_fund_codes}

    def is_active(c):
        return not (
            c in exit_set
            and float(request.initial_holdings.get(c, 0.0)) <= 1e-12
            and float(request.weights.get(c, 0.0)) <= 1e-12
        )

    align_codes = {c for c in request.fund_codes if is_active(c)}
    anchors = [
        c
        for c in strategic_fund_codes(routes._universe(request), request.substitute_for)
        if c in align_codes or c == "RiskFree"
    ]
    fund_df, fund_names, data_warnings, history_window = routes._load_research_data(
        request, anchors, append_warnings=False
    )
    daily_nav, daily_tr = (
        fund_df.attrs.get("daily_nav"),
        fund_df.attrs.get("daily_total_return"),
    )
    fund_df, fund_names = ensure_risk_free_column(
        fund_df,
        fund_names,
        weights_dict=request.weights,
        holdings_dict=request.initial_holdings,
    )
    validate_initial_holdings(request.initial_holdings, list(fund_df.columns))
    categories = normalize_asset_categories(
        list(fund_df.columns), request.asset_categories
    )

    participating = [c for c in fund_df.columns if is_active(c)]
    part_set, acct_active = (
        set(participating),
        [c for c in participating if c != "RiskFree"],
    )
    history_window = build_history_window_summary(
        fund_df,
        fund_names,
        request.start_date,
        request.end_date,
        anchors,
        request.asset_categories,
        account_codes=acct_active,
    )
    if exec_subs := part_set & set(request.substitute_for):
        replay_frame = fund_df.dropna(subset=sorted(exec_subs))
        if replay_frame.empty:
            raise ValueError("指定回测区间内没有所有可执行替代标的均有净值的月份。")
        if len(replay_frame) < len(fund_df):
            fund_df = replay_frame
            history_window = apply_replay_window_to_summary(
                history_window,
                fund_df,
                exec_subs,
                fund_names,
                account_codes=acct_active,
            )
            data_warnings.append(
                f"主标的研究窗口从 {history_window['actual_start_date']} 起；账户回放需要替代标的报价，从 {fund_df.index[0]:%Y-%m-%d} 起。"
            )
    routes._append_history_warnings(data_warnings, history_window)
    acct_actions = tuple(
        a
        for a in fund_df.attrs.get("corporate_actions", ())
        if a.asset_code in part_set
    )
    est_nav, quality_warnings = routes.estimation_total_return_nav(
        fund_df,
        allow_degraded_research=request.allow_partial_return_data_for_research,
        required_codes=participating,
    )
    nav_adjusted = routes._prepare_nav(est_nav, request)

    shared = {
        **routes._shared_sim_kwargs(request, categories, daily_nav),
        "simulation": routes.simulation_inputs(request),
        "corporate_actions": acct_actions,
        **{
            k: getattr(request, k)
            for k in (
                "initial_holdings",
                "initial_cash",
                "available_existing_cash",
                "redemption_limits",
                "exit_fund_codes",
                "min_purchase_amount",
                "amount_step",
                "account_distribution_policy",
            )
        },
    }
    bt_common = {
        **shared,
        "buy_fee": request.buy_fee,
        "sell_fee": request.sell_fee,
        "rebalance_trim_mode": request.rebalance_trim_mode,
        "reuse_settled_sale_proceeds": request.reuse_settled_sale_proceeds,
        "estimation_nav": nav_adjusted,
        "daily_estimation_nav": daily_tr,
    }
    baseline = {
        **bt_common,
        "strategy_mode": "fixed_weight",
        "rebalance_enabled": False,
    }
    bench = routes._benchmark_rate(request)
    return {
        "lump_sum": routes.backtest_fixed_target(
            fund_df,
            request.weights,
            request.monthly_investment,
            **baseline,
            contributions={fund_df.index[0]: request.monthly_investment * len(fund_df)},
        ),
        "history_window": history_window,
        "dca": routes.backtest_fixed_target(
            fund_df, request.weights, request.monthly_investment, **baseline
        ),
        "fixed_target": routes.backtest_fixed_target(
            fund_df,
            request.weights,
            request.monthly_investment,
            **bt_common,
            rebalance_enabled=request.rebalance_enabled,
            risk_free_rate=bench,
            strategy_mode=request.strategy_mode,
            **routes._strategy_constraint_kwargs(request),
        ),
        "asset_categories": categories,
        "walk_forward": routes.evaluate_executable_walk_forward(
            nav_adjusted,
            request.fund_fees,
            monthly_investment=request.monthly_investment,
            rebalance_enabled=request.rebalance_enabled,
            group_rebalance_trim_mode=request.rebalance_trim_mode,
            buy_fees=request.buy_fee,
            sell_fees=request.sell_fee,
            risk_free_rate=bench,
            include_covariance_ablation=True,
            execution_nav=fund_df,
            **shared,
            **routes._strategy_constraint_kwargs(request),
        )
        if request.include_walk_forward
        else None,
        "warnings": [*data_warnings, *quality_warnings],
    }
