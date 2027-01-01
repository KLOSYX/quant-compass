"""Out-of-sample rolling executable walk-forward comparison and ablations."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from core.backtest import (
    init_simulation,
    ledger_wealth,
    make_sim_ctx,
    run_simulation_month,
)
from core.domain import (
    ASSET_CATEGORIES,
    DEFAULT_RISK_HORIZON_DAYS,
    MIN_CVAR_TAIL_OBSERVATIONS,
    MIN_SORTINO_DOWNSIDE_OBSERVATIONS,
    MIN_WALK_FORWARD_EVALUATION_MONTHS,
    MIN_WALK_FORWARD_TRAIN_MONTHS,
    calculate_exposure_metrics,
    normalize_asset_categories,
)
from core.execution_optimizer import build_execution_covariance, strategic_fund_codes
from core.frontier import (
    WALK_FORWARD_METRIC_BASIS,
    calculate_efficient_frontier,
    compare_walk_forward_covariance,
)
from core.ledger import AccountUnitLedger, SimulationCash
from core.rebalancing import completed_returns
from core.risk import (
    cvar_tail_observation_count,
    decompose_selected_weights,
    summarize_monthly_returns,
    validate_initial_holdings,
)

WALK_FORWARD_STRATEGIES = ("equal_weight_dca", "fixed_weight_dca", "full_strategy")


@dataclass
class _State:
    ledger: AccountUnitLedger
    initial_wealth: float
    book: SimulationCash | None = None
    ext_contrib: float = 0.0
    returns: list[float] = field(default_factory=list)
    unit_nav_h: dict = field(default_factory=dict)
    wealth_h: dict = field(default_factory=dict)
    audit: list[dict] = field(default_factory=list)
    cash_exp: list[float] = field(default_factory=list)
    exec_dev: list[float] = field(default_factory=list)
    w_drifts: list[float] = field(default_factory=list)
    act_drifts: list[float] = field(default_factory=list)
    transmissions: list[float] = field(default_factory=list)
    cat_exp: list[dict[str, float]] = field(default_factory=list)
    te_before: list[float] = field(default_factory=list)
    te_after: list[float] = field(default_factory=list)
    lots: list[tuple[int, float]] = field(default_factory=list)
    totals: dict[str, float] = field(
        default_factory=lambda: dict.fromkeys(
            ("trade", "fee", "unfilled", "unspent", "sub", "sells", "fallbacks"), 0.0
        )
    )
    prev_w: pd.Series | None = None
    prev_act_w: pd.Series | None = None


def _mean0(xs) -> float:
    return float(np.mean(xs)) if xs else 0.0


def _summarize(st: _State, rf: float, cvar_conf: float) -> dict:
    rets = pd.Series(st.returns, dtype=float)
    obs = len(rets)
    down_obs = tail_obs = 0
    ann_ret = vol = sharpe = worst = cvar = max_dd = 0.0
    sortino = avg_log = None
    if obs:
        base = summarize_monthly_returns(rets, cvar_confidence=cvar_conf)
        ann_ret, vol, max_dd, cvar = (
            float(base[k])
            for k in (
                "annualized_return",
                "annualized_volatility",
                "max_drawdown",
                "cvar_loss",
            )
        )
        sharpe = float((ann_ret - rf) / vol) if vol > 1e-9 else 0.0
        m_rf = (1 + rf) ** (1 / 12) - 1
        down_obs = int((rets < m_rf).sum())
        down_dev = float(
            np.sqrt(np.mean(np.square(np.minimum(rets - m_rf, 0.0)))) * np.sqrt(12)
        )
        sortino = float((ann_ret - rf) / down_dev) if down_dev > 1e-9 else None
        worst, tail_obs = float(rets.min()), cvar_tail_observation_count(obs, cvar_conf)
        avg_log = float(np.log1p(rets).mean()) if (rets > -1).all() else None

    wealths = list(st.wealth_h.values())
    final_w = float(wealths[-1]) if wealths else st.initial_wealth
    avg_w = float(np.mean(wealths)) if wealths else max(st.initial_wealth, 1.0)
    reasons = [
        r
        for cond, r in (
            (obs < MIN_WALK_FORWARD_EVALUATION_MONTHS, "short_evaluation_window"),
            (tail_obs < MIN_CVAR_TAIL_OBSERVATIONS, "insufficient_cvar_tail"),
            (
                down_obs < MIN_SORTINO_DOWNSIDE_OBSERVATIONS,
                "insufficient_sortino_downside_months",
            ),
        )
        if cond
    ]
    avg_drift, t = _mean0(st.w_drifts), st.totals
    return {
        "observations": obs,
        "metric_basis": "unit_nav_after_external_cash_flows",
        "external_cash_flow_timing": "start_of_period_unit_issuance",
        "annualized_return": ann_ret,
        "average_monthly_log_return": avg_log,
        "annualized_volatility": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "sortino_downside_observations": down_obs,
        "sortino_confidence_status": "adequate"
        if down_obs >= MIN_SORTINO_DOWNSIDE_OBSERVATIONS
        else "low",
        "worst_month": worst,
        "cvar_loss": cvar,
        "cvar_confidence": cvar_conf,
        "cvar_tail_observations": tail_obs,
        "cvar_confidence_status": "adequate"
        if tail_obs >= MIN_CVAR_TAIL_OBSERVATIONS
        else "low",
        "evidence_quality": {
            "status": "low" if reasons else "adequate",
            "evaluation_months": obs,
            "minimum_evaluation_months": MIN_WALK_FORWARD_EVALUATION_MONTHS,
            "reasons": reasons,
        },
        "max_drawdown": max_dd,
        "final_wealth": final_w,
        "total_external_capital": st.initial_wealth + st.ext_contrib,
        "total_turnover": t["trade"] / max(avg_w, 1.0),
        "total_transaction_fees": t["fee"],
        "average_cash_exposure": _mean0(st.cash_exp),
        "max_cash_exposure": max(st.cash_exp, default=0.0),
        "total_unfilled_target_gap": t["unfilled"],
        "average_execution_deviation": _mean0(st.exec_dev),
        "max_execution_deviation": max(st.exec_dev, default=0.0),
        "average_weight_drift": avg_drift,
        "average_frontier_target_weight_change": avg_drift,
        "average_actual_basket_weight_change": _mean0(st.act_drifts),
        "average_frontier_change_transmission": _mean0(st.transmissions),
        "months_with_frontier_target_change": sum(c > 1e-9 for c in st.w_drifts),
        "months_with_executed_frontier_change": sum(c > 1e-9 for c in st.act_drifts),
        "frontier_change_observations": len(st.w_drifts),
        "frontier_transmission_observations": len(st.transmissions),
        "average_asset_category_exposures": {
            cat: float(np.mean([e.get(cat, 0.0) for e in st.cat_exp]))
            for cat in ASSET_CATEGORIES
        },
        "sell_count": int(t["sells"]),
        "total_unspent_execution_budget": t["unspent"],
        "total_substitute_purchases": t["sub"],
        "average_tracking_error_before": float(np.mean(st.te_before))
        if st.te_before
        else None,
        "average_tracking_error_after": float(np.mean(st.te_after))
        if st.te_after
        else None,
        "allocation_fallback_count": int(t["fallbacks"]),
        "average_holding_period_months": (
            sum((obs - m) * amt for m, amt in st.lots) / sum(amt for _, amt in st.lots)
            if st.lots
            else None
        ),
        "final_cash": float(st.ledger.cash),
        "final_reusable_cash": float(st.book.cash),
        "final_pending_sale_proceeds": float(st.ledger.pending_sale_proceeds()),
        "final_total_receivables": float(st.ledger.total_receivables()),
        "unit_nav_history": st.unit_nav_h,
        "wealth_history": st.wealth_h,
        "data_access_audit": st.audit,
    }


def _record_step(
    st: _State,
    exe,
    risky_w: pd.Series,
    risky_codes: list[str],
    total_w: float,
    s_date,
    r_date,
    r_nav,
    nav_before: float,
    has_rf: bool,
    norm_cats,
    corp_actions,
    action_nav,
    dist_policy,
):
    diag, t = exe.allocation_diagnostics, st.totals
    t["fee"] += exe.transaction_fees
    t["unspent"] += float(diag.get("unspent_budget", 0.0) or 0.0)
    t["sub"] += sum(float(v) for v in (diag.get("substitute_purchases") or {}).values())
    for k, buf in (
        ("tracking_error_before", st.te_before),
        ("tracking_error_after", st.te_after),
    ):
        if diag.get(k) is not None:
            buf.append(float(diag[k]))
    t["fallbacks"] += int(bool(diag.get("fallback_used")))
    bought = exe.total_gross_buy + exe.risk_free_gross_buy
    if bought > 0:
        st.lots.append((len(st.returns) + 1, bought))
    t["trade"] += bought + exe.total_gross_sell
    t["sells"] += sum(f.gross_sell > 1e-9 for f in exe.funds.values()) + int(
        exe.risk_free_gross_sell > 1e-9
    )
    t["unfilled"] += max(
        0.0,
        sum(max(0.0, f.gap) * (1 + f.buy_fee_rate) for f in exe.funds.values())
        - exe.total_gross_buy,
    )

    closing_w = (
        sum(f.executable_holding for f in exe.funds.values())
        + exe.risk_free_after
        + exe.cash_after
        + exe.pending_sale_proceeds
    )
    abs_diff = (
        sum(abs(f.executable_holding - f.target_holding) for f in exe.funds.values())
        + abs(exe.risk_free_after - exe.target_risk_free)
        + abs(exe.cash_after - exe.target_cash)
    )
    st.exec_dev.append(float(abs_diff / (2 * max(total_w, closing_w, 1.0))))

    def _norm(s: pd.Series) -> pd.Series:
        tot = float(s.sum())
        return s / tot if tot > 0 else s * 0.0

    cur_w = _norm(risky_w.reindex(risky_codes).fillna(0.0))
    act_w = _norm(
        pd.Series(
            {c: exe.funds[c].executable_holding for c in risky_codes}, dtype=float
        )
    )
    f_chg = a_chg = 0.0
    trans = None
    if st.prev_w is not None:
        td, ad = cur_w - st.prev_w, act_w - st.prev_act_w
        f_chg, a_chg = float(td.abs().sum() / 2), float(ad.abs().sum() / 2)
        st.w_drifts.append(f_chg)
        st.act_drifts.append(a_chg)
        if (t_move := float(td.abs().sum())) > 1e-9:
            aligned = sum(
                min(abs(float(ad[c])), abs(float(td[c])))
                for c in risky_codes
                if float(ad[c]) * float(td[c]) > 0
            )
            trans = float(np.clip(aligned / t_move, 0.0, 1.0))
            st.transmissions.append(trans)
    st.prev_w, st.prev_act_w = cur_w, act_w

    st.ledger.process_actions(corp_actions, s_date, r_date, action_nav, dist_policy)
    r_h, r_rf, r_wealth, r_unit_nav = ledger_wealth(st.ledger, r_nav, risky_codes)
    st.returns.append(float(r_unit_nav / nav_before - 1.0))
    d_key = r_date.strftime("%Y-%m")
    st.unit_nav_h[d_key], st.wealth_h[d_key] = r_unit_nav, r_wealth
    st.cash_exp.append(st.ledger.cash / r_wealth if r_wealth > 0 else 0.0)
    st.cat_exp.append(
        calculate_exposure_metrics(
            {**r_h, **({"RiskFree": r_rf} if has_rf else {})},
            total_wealth=r_wealth,
            asset_categories=norm_cats,
        )["category_exposures"]
    )
    st.audit.append(
        {
            "authorize_settled_next_period": st.book.authorize,
            "carry_cash": st.book.carry,
            "training_end": s_date.strftime("%Y-%m-%d"),
            "execution_date": s_date.strftime("%Y-%m-%d"),
            "realized_date": r_date.strftime("%Y-%m-%d"),
            "target_fund_position": sum(f.target_holding for f in exe.funds.values())
            / total_w
            if total_w > 0
            else 0.0,
            "actual_fund_position": float(
                sum(f.executable_holding for f in exe.funds.values()) / closing_w
            )
            if closing_w > 0
            else 0.0,
            "frontier_target_weight_change": f_chg,
            "actual_basket_weight_change": a_chg,
            "frontier_change_transmission": trans,
            "frontier_target_weights": {c: float(cur_w[c]) for c in risky_codes},
            "actual_basket_weights": {c: float(act_w[c]) for c in risky_codes},
            "allocation_diagnostics": dict(diag),
        }
    )


def evaluate_executable_walk_forward(
    df_nav: pd.DataFrame,
    fund_fees: Mapping[str, float],
    *,
    monthly_investment: float,
    initial_holdings: Mapping[str, float] | None = None,
    initial_cash: float = 0.0,
    buy_fees: Mapping[str, float] | None = None,
    sell_fees: Mapping[str, float] | None = None,
    fund_investment_limits: Mapping[str, object] | None = None,
    min_train_months: int = MIN_WALK_FORWARD_TRAIN_MONTHS,
    estimation_window: int = 36,
    risk_free_rate: float = 0.0,
    minimum_cash_reserve: float = 0.0,
    enable_cvar_constraint: bool = True,
    cvar_confidence: float = 0.95,
    cvar_limit: float = 0.08,
    enable_drawdown_constraint: bool = True,
    max_drawdown_limit: float = 0.2,
    daily_nav: pd.DataFrame | None = None,
    risk_horizon_days: int = DEFAULT_RISK_HORIZON_DAYS,
    include_covariance_ablation: bool = False,
    asset_categories: Mapping[str, str] | None = None,
    substitute_for: Mapping[str, str] | None = None,
    execution_allocation_method: str = "proportional_gap",
    planning_period_days: int = 30,
    planned_purchase_days: int | None = None,
    execution_nav: pd.DataFrame | None = None,
    corporate_actions=(),
    account_distribution_policy="cash",
    min_purchase_amount=0.0,
    amount_step=0.01,
    rebalance_enabled=True,
    rebalance_band=0.02,
    group_rebalance_trim_mode="to_band",
    simulation=None,
    available_existing_cash=0.0,
    redemption_limits=None,
    exit_fund_codes: Sequence[str] | None = None,
) -> dict:
    if monthly_investment < 0 or initial_cash < 0:
        raise ValueError("monthly_investment and initial_cash must be non-negative")
    cols = list(df_nav.columns)
    init_h = validate_initial_holdings(
        initial_holdings, cols, universe_name="walk-forward universe"
    )

    def empty(status: str, **extra) -> dict:
        return {
            "status": status,
            "minimum_training_months": min_train_months,
            "available_months": max(0, len(df_nav) - 1),
            "strategies": {},
            **extra,
        }

    if len(df_nav) <= min_train_months:
        return empty("insufficient_data")
    risky_codes = [c for c in cols if c != "RiskFree"]
    strategic_codes = strategic_fund_codes(risky_codes, substitute_for)
    if not risky_codes:
        return empty("not_applicable")

    norm_exits = tuple(dict.fromkeys(str(c) for c in (exit_fund_codes or ())))
    exit_set = set(norm_exits)
    if bad := sorted(exit_set - set(risky_codes)):
        raise ValueError(
            "exit_fund_codes contain assets outside the walk-forward universe: "
            + ", ".join(bad)
        )
    norm_cats = normalize_asset_categories(cols, asset_categories)
    inert_exits = {c for c in exit_set if float(init_h.get(c, 0.0)) <= 1e-12}
    acct_nav = (
        df_nav
        if execution_nav is None
        else execution_nav.reindex(index=df_nav.index, columns=cols)
    )
    req_nav = acct_nav[[c for c in cols if c not in inert_exits]]
    if (
        req_nav.isna().any().any()
        or (req_nav <= 0).any().any()
        or any((acct_nav[c].dropna() <= 0).any() for c in inert_exits)
    ):
        raise ValueError("execution prices must cover every replay date and asset")
    if not strategic_codes:
        raise ValueError("at least one strategic fund is required")
    active_strategic = [c for c in strategic_codes if c not in exit_set]
    if not active_strategic:
        return empty("not_applicable", reason="no_non_exited_strategic_funds")

    has_rf, active_cov = (
        "RiskFree" in cols,
        [c for c in risky_codes if c not in inert_exits],
    )
    first_row = acct_nav.iloc[min_train_months - 1]
    alloc_base = (
        "full_strategy_proportional_gap"
        if execution_allocation_method == "constrained_tracking"
        else None
    )
    all_names = (
        *WALK_FORWARD_STRATEGIES,
        *(["full_strategy_ledoit_wolf"] if include_covariance_ablation else []),
        *([alloc_base] if alloc_base else []),
    )
    invested0 = sum(
        float(init_h.get(c, 0.0) or 0.0) for c in [*risky_codes, "RiskFree"]
    )
    wealth0 = float(sum(float(v or 0.0) for v in init_h.values())) + float(
        initial_cash or 0.0
    )
    states = {}
    for n in all_names:
        ledger, book = init_simulation(
            first_row,
            risky_codes,
            init_h,
            initial_cash,
            available_existing_cash,
            minimum_cash_reserve,
            simulation,
            include_rf=has_rf,
        )
        st = _State(ledger, wealth0 + book.pending, book=book)
        if invested0 > 0:
            st.lots.append((0, invested0))
        states[n] = st

    equal_w, fixed_w = (
        dict.fromkeys(active_strategic, 1.0 / len(active_strategic)),
        None,
    )
    history = completed_returns(df_nav, df_nav.index[-1])
    frontier_cols = [*active_strategic, *(["RiskFree"] if has_rf else [])]
    action_nav = daily_nav if daily_nav is not None else acct_nav
    base_ctx = make_sim_ctx(
        rebalance_band=rebalance_band,
        redemption_limits=redemption_limits,
        buy_fees=buy_fees,
        sell_fees=sell_fees,
        investment_limits=fund_investment_limits,
        minimum_cash_reserve=minimum_cash_reserve,
        exit_fund_codes=norm_exits,
        substitute_for=substitute_for,
        planning_period_days=planning_period_days,
        planned_purchase_days=planned_purchase_days,
        min_purchase_amount=min_purchase_amount,
        amount_step=amount_step,
        group_rebalance_trim_mode=group_rebalance_trim_mode,
    )

    for r_pos in range(min_train_months, len(df_nav)):
        s_pos = r_pos - 1
        train_df = df_nav.iloc[: s_pos + 1]
        s_date, r_date, s_nav, r_nav = (
            df_nav.index[s_pos],
            df_nav.index[r_pos],
            acct_nav.iloc[s_pos],
            acct_nav.iloc[r_pos],
        )
        f_train = train_df[frontier_cols]

        def min_risk_w(method="fixed_20"):
            if len(f_train) < 3:
                return None
            f = (
                calculate_efficient_frontier(f_train, dict(fund_fees))
                if method == "fixed_20"
                else calculate_efficient_frontier(
                    f_train, dict(fund_fees), covariance_method=method
                )
            )
            return min(f, key=lambda p: float(p["risk"]))["weights"] if f else None

        dyn_w = min_risk_w("fixed_20") or equal_w
        cand_w = min_risk_w("ledoit_wolf") if include_covariance_ablation else None
        fixed_w = fixed_w or dict(dyn_w)
        strat_w = {
            "equal_weight_dca": equal_w,
            "fixed_weight_dca": fixed_w,
            "full_strategy": dyn_w,
            **({"full_strategy_ledoit_wolf": cand_w} if cand_w else {}),
            **({alloc_base: dyn_w} if alloc_base else {}),
        }
        for name, weights in strat_w.items():
            st = states[name]
            st.book.open()
            _, _, wealth_before, nav_before = ledger_wealth(
                st.ledger, s_nav, risky_codes
            )
            st.ext_contrib += monthly_investment
            risky_w = decompose_selected_weights(weights, cols)["risky_weights"]
            exe, _, _ = run_simulation_month(
                columns=cols,
                ledger=st.ledger,
                book=st.book,
                nav_row=s_nav,
                risky_codes=risky_codes,
                policy_id=name,
                weights=weights,
                as_of=s_date,
                contrib=monthly_investment,
                monthly_returns=history,
                ctx_kwargs={
                    **base_ctx,
                    "rebalance_enabled": rebalance_enabled
                    and name != "equal_weight_dca",
                    "allocation_method": "proportional_gap"
                    if name == alloc_base
                    else execution_allocation_method,
                    "execution_covariance": build_execution_covariance(
                        train_df,
                        active_cov,
                        estimation_window=estimation_window,
                        covariance_method="ledoit_wolf"
                        if name == "full_strategy_ledoit_wolf"
                        else "fixed_20",
                    ),
                },
            )
            _record_step(
                st,
                exe,
                risky_w,
                risky_codes,
                wealth_before + monthly_investment,
                s_date,
                r_date,
                r_nav,
                nav_before,
                has_rf,
                norm_cats,
                corporate_actions,
                action_nav,
                account_distribution_policy,
            )

    strategies = {
        n: _summarize(states[n], risk_free_rate, cvar_confidence)
        for n in WALK_FORWARD_STRATEGIES
    }
    alloc_ablation = None
    if alloc_base:
        base_m, cand_m = (
            _summarize(states[alloc_base], risk_free_rate, cvar_confidence),
            strategies["full_strategy"],
        )
        ok = (
            cand_m["average_execution_deviation"]
            <= base_m["average_execution_deviation"] + 1e-9
            and cand_m["max_drawdown"] <= base_m["max_drawdown"] + 0.01
            and cand_m["total_transaction_fees"]
            <= base_m["total_transaction_fees"] * 1.05 + 1e-9
        )
        alloc_ablation = {
            "evaluation_scope": "complete_executable_strategy",
            "baseline_method": "proportional_gap",
            "candidate_method": "constrained_tracking",
            "auto_switched": False,
            "promotion_status": "candidate" if ok else "retain_proportional",
            "selection_rule": "lower_execution_deviation_with_noninferior_drawdown_and_fees",
            "baseline": base_m,
            "candidate": cand_m,
        }
    return {
        "status": "ok",
        "minimum_training_months": min_train_months,
        "evaluation_months": len(next(iter(states.values())).returns),
        "selection_rule": "training_only_minimum_variance_reference",
        "limit_history_assumption": "fixed_user_scenario",
        "cash_flow_policy": "identical_initial_capital_and_monthly_contributions",
        "metric_basis": WALK_FORWARD_METRIC_BASIS,
        "strategies": strategies,
        "covariance_ablation": compare_walk_forward_covariance(
            states["full_strategy"], states["full_strategy_ledoit_wolf"], risk_free_rate
        )
        if include_covariance_ablation
        else None,
        "allocation_ablation": alloc_ablation,
    }
