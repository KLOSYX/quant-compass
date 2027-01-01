"""Strategy parameter validation, shared simulation step, and fixed-target / baseline backtesting."""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pandas as pd

from core.decision import ExecutionContext, PortfolioState, StrategySpec, plan_month
from core.domain import (
    DEFAULT_CVAR_CONFIDENCE,
    DEFAULT_CVAR_LIMIT,
    DEFAULT_ESTIMATION_WINDOW,
    DEFAULT_MAX_DRAWDOWN_LIMIT,
    DEFAULT_RISK_HORIZON_DAYS,
    DEFAULT_STRATEGY_MODE,
    InvalidInputError,
    VALID_STRATEGY_MODES,
    calculate_exposure_metrics,
    non_negative_number,
    normalize_asset_categories,
)
from core.execution_optimizer import build_execution_covariance
from core.ledger import (
    AccountUnitLedger,
    SimulationCash,
    groups_for,
    performance_summary,
)
from core.rebalancing import completed_returns
from core.risk import (
    calculate_max_drawdown,
    decompose_selected_weights,
    normalize_weights,
    validate_initial_holdings,
    validate_weight_universe,
)

_EXEC_FUND_KEYS = (
    "action",
    "allocation_state",
    "current_holding",
    "target_holding",
    "executable_holding",
    "gross_buy",
    "gross_sell",
    "net_sell_proceeds",
    "execution_role",
    "buy_source",
)


def validate_strategy_params(
    *,
    strategy_mode: str,
    estimation_window: int,
    minimum_cash_reserve: float,
    enable_cvar_constraint: bool,
    cvar_confidence: float,
    cvar_limit: float,
    enable_drawdown_constraint: bool,
    max_drawdown_limit: float,
    risk_horizon_days: int = DEFAULT_RISK_HORIZON_DAYS,
) -> None:
    checks = (
        (
            strategy_mode in VALID_STRATEGY_MODES,
            f"strategy_mode must be one of {sorted(VALID_STRATEGY_MODES)}",
        ),
        (estimation_window >= 6, "estimation_window must be >= 6"),
        (minimum_cash_reserve >= 0, "minimum_cash_reserve must be >= 0"),
        (
            isinstance(enable_cvar_constraint, bool),
            "enable_cvar_constraint must be a boolean",
        ),
        (
            isinstance(enable_drawdown_constraint, bool),
            "enable_drawdown_constraint must be a boolean",
        ),
        (0.5 < cvar_confidence < 0.999, "cvar_confidence must be in (0.5, 0.999)"),
        (0 < cvar_limit < 1, "cvar_limit must be in (0, 1)"),
        (0 < max_drawdown_limit < 1, "max_drawdown_limit must be in (0, 1)"),
        (5 <= risk_horizon_days <= 63, "risk_horizon_days must be within [5, 63]"),
    )
    for ok, msg in checks:
        if not ok:
            raise InvalidInputError(msg)


def _cagr(ratio: float, start, end) -> float:
    years = (end - start).days / 365.25
    return (
        0.0 if years <= 0 else (float(ratio ** (1 / years) - 1) if ratio > 0 else -1.0)
    )


def _ym(mapping: Mapping) -> dict:
    return {d.strftime("%Y-%m"): v for d, v in mapping.items()}


def _unit_nav_backtest_summary(
    df_nav, port_h, nav_h, attr_h, ext_flows, total_invested
) -> dict:
    port_s, nav_s = pd.Series(port_h), pd.Series(nav_h)
    dd_nav = float(
        calculate_max_drawdown(
            pd.concat([pd.Series([1.0]), nav_s.reset_index(drop=True)])
        )
    )
    dd_val = float(calculate_max_drawdown(port_s))
    final_nav = float(nav_s.iloc[-1]) if not nav_s.empty else 1.0
    final_val = list(port_h.values())[-1]
    return {
        "total_invested": total_invested,
        "final_value": final_val,
        "final_unit_nav": final_nav,
        "annualized_return": _cagr(final_nav, df_nav.index[0], df_nav.index[-1]),
        "max_drawdown": dd_nav,
        "max_drawdown_value": dd_val,
        "max_drawdown_nav": dd_nav,
        "monthly_max_drawdown": dd_nav,
        **performance_summary(nav_s, ext_flows, final_val),
        "history": _ym(port_h),
        "attribution": _ym(attr_h),
    }


def init_ledger_shares(
    nav_row: pd.Series,
    risky_cols: list[str],
    init_h: Mapping[str, float],
    *,
    include_rf: bool,
) -> dict[str, float]:
    keys = [*risky_cols, *(["RiskFree"] if include_rf else [])]
    return {
        c: (
            v / float(nav_row[c])
            if (v := float(init_h.get(c, 0.0) or 0.0)) > 0
            else 0.0
        )
        for c in keys
    }


def valuate_holdings(
    ledger: AccountUnitLedger, nav_row: pd.Series, risky_codes: list[str]
) -> tuple[dict[str, float], float]:
    def _val(c: str) -> float:
        s = ledger.shares.get(c, 0.0)
        return s * float(nav_row[c]) if s > 1e-12 else 0.0

    rf = _val("RiskFree") if "RiskFree" in nav_row.index else 0.0
    return {c: _val(c) for c in risky_codes}, rf


def ledger_wealth(
    ledger: AccountUnitLedger, nav_row: pd.Series, risky_codes: list[str]
) -> tuple[dict[str, float], float, float, float]:
    h, rf = valuate_holdings(ledger, nav_row, risky_codes)
    wealth = float(sum(h.values()) + rf + ledger.cash + ledger.total_receivables())
    unit_nav = wealth / ledger.total_units if ledger.total_units > 0 else 1.0
    return h, rf, wealth, unit_nav


def init_simulation(
    nav_row: pd.Series,
    risky_codes: list[str],
    init_h: Mapping[str, float],
    initial_cash: float,
    available_existing_cash: float,
    minimum_cash_reserve: float,
    simulation,
    *,
    include_rf: bool,
) -> tuple[AccountUnitLedger, SimulationCash]:
    ledger = AccountUnitLedger.initialize(
        init_ledger_shares(nav_row, risky_codes, init_h, include_rf=include_rf),
        float(initial_cash or 0.0),
        nav_row.to_dict(),
    )
    book = SimulationCash(
        ledger, available_existing_cash, minimum_cash_reserve, simulation
    )
    return ledger, book


def make_sim_ctx(
    *,
    rebalance_band,
    redemption_limits,
    buy_fees,
    sell_fees,
    investment_limits,
    minimum_cash_reserve,
    exit_fund_codes,
    substitute_for,
    planning_period_days,
    planned_purchase_days,
    min_purchase_amount,
    amount_step,
    **extra,
) -> dict:
    exits = tuple(exit_fund_codes or ())
    return dict(
        rebalance_band=rebalance_band,
        redemption_limits=redemption_limits or {},
        buy_fees=buy_fees or {},
        sell_fees=sell_fees or {},
        investment_limits=investment_limits or {},
        minimum_cash_reserve=minimum_cash_reserve,
        allow_sales=bool(exits),
        exit_fund_codes=exits,
        substitution_groups=groups_for(substitute_for),
        planning_period_days=planning_period_days,
        planned_purchase_days=planned_purchase_days,
        min_purchase_amount=min_purchase_amount,
        amount_step=amount_step,
        **extra,
    )


def run_simulation_month(
    *,
    columns,
    ledger: AccountUnitLedger,
    book: SimulationCash,
    nav_row: pd.Series,
    risky_codes: list[str],
    policy_id: str,
    weights: Mapping[str, float],
    as_of,
    contrib: float,
    monthly_returns,
    ctx_kwargs: dict,
):
    cash_before = ledger.cash
    holdings_now, rf_now = valuate_holdings(ledger, nav_row, risky_codes)
    if contrib > 0:
        ledger.contribute(as_of, contrib, nav_row.to_dict())
    exe = plan_month(
        columns=columns,
        state=PortfolioState(
            holdings={**holdings_now, "RiskFree": rf_now}, cash=cash_before
        ),
        strategy=StrategySpec(policy_id, weights),
        context=ExecutionContext(monthly_budget=contrib, **book.inputs(), **ctx_kwargs),
        as_of=as_of,
        monthly_returns=monthly_returns,
        advisory=False,
    )
    ledger.apply_execution(exe, nav_row.to_dict())
    book.close(exe)
    return exe, holdings_now, rf_now


def _simple_setup(df_nav, weights_dict, initial_holdings):
    cols = list(df_nav.columns)
    init_h = validate_initial_holdings(initial_holdings, cols)
    validate_weight_universe(weights_dict, cols)
    return cols, init_h, normalize_weights(weights_dict, cols)


def backtest_lump_sum(
    df_nav, weights_dict, total_investment, initial_holdings=None, initial_cash=0.0
):
    cols, init_h, weights = _simple_setup(df_nav, weights_dict, initial_holdings)
    nav0 = df_nav.iloc[0]
    shares = pd.Series(
        {
            c: (init_h.get(c, 0.0) + total_investment * weights[c]) / nav0[c]
            for c in cols
        },
        dtype=float,
    )
    committed = total_investment + sum(init_h.values()) + initial_cash
    vals = df_nav.dot(shares.T) + initial_cash
    dd_val = float(calculate_max_drawdown(pd.Series(vals)))
    dd_nav = float(calculate_max_drawdown(pd.Series(vals) / committed))
    return {
        "total_invested": committed,
        "final_value": vals.iloc[-1],
        "annualized_return": _cagr(
            vals.iloc[-1] / committed, df_nav.index[0], df_nav.index[-1]
        )
        if committed > 0
        else 0.0,
        "max_drawdown": dd_nav,
        "max_drawdown_value": dd_val,
        "max_drawdown_nav": dd_nav,
        "history": _ym(vals.to_dict()),
        "attribution": {
            d.strftime("%Y-%m"): {**r.to_dict(), "Cash": initial_cash}
            for d, r in df_nav.multiply(shares, axis="columns").iterrows()
        },
    }


def backtest_dca(
    df_nav, weights_dict, monthly_investment, initial_holdings=None, initial_cash=0.0
):
    cols, init_h, weights = _simple_setup(df_nav, weights_dict, initial_holdings)
    shares = pd.Series(
        {c: init_h.get(c, 0.0) / df_nav.iloc[0][c] for c in cols}, dtype=float
    )
    total_invested = total_units = float(sum(init_h.values()) + initial_cash)
    port_h, attr_h, nav_h = {}, {}, {}
    ext_flows = [(df_nav.index[0], total_invested)] if total_invested > 0 else []
    for ts, nav_row in df_nav.iterrows():
        unit_nav = (
            ((shares * nav_row).sum() + initial_cash) / total_units
            if total_units > 0
            else 1.0
        )
        total_invested += monthly_investment
        if monthly_investment > 0:
            ext_flows.append((ts, monthly_investment))
        if unit_nav > 0:
            total_units += monthly_investment / unit_nav
        shares += (monthly_investment * weights) / nav_row
        vals = shares * nav_row
        attr_h[ts] = {**vals.to_dict(), "Cash": initial_cash}
        port_h[ts] = vals.sum() + initial_cash
        nav_h[ts] = port_h[ts] / total_units if total_units > 0 else 1.0
    return _unit_nav_backtest_summary(
        df_nav, port_h, nav_h, attr_h, ext_flows, total_invested
    )


def backtest_fixed_target(
    df_nav,
    weights_dict,
    monthly_investment,
    initial_holdings=None,
    buy_fee: dict[str, float] | None = None,
    sell_fee: dict[str, float] | None = None,
    risk_free_rate: float = 0.0,
    strategy_mode: str = DEFAULT_STRATEGY_MODE,
    estimation_window: int = DEFAULT_ESTIMATION_WINDOW,
    minimum_cash_reserve: float = 0.0,
    enable_cvar_constraint: bool = True,
    cvar_confidence: float = DEFAULT_CVAR_CONFIDENCE,
    cvar_limit: float = DEFAULT_CVAR_LIMIT,
    enable_drawdown_constraint: bool = True,
    max_drawdown_limit: float = DEFAULT_MAX_DRAWDOWN_LIMIT,
    initial_cash: float = 0.0,
    fund_investment_limits: dict[str, object] | None = None,
    exit_fund_codes=None,
    reuse_settled_sale_proceeds: bool = False,
    asset_categories: dict[str, str] | None = None,
    daily_nav: pd.DataFrame | None = None,
    risk_horizon_days: int = DEFAULT_RISK_HORIZON_DAYS,
    substitute_for: dict[str, str] | None = None,
    execution_allocation_method: str = "proportional_gap",
    planning_period_days: int = 30,
    planned_purchase_days: int | None = None,
    estimation_nav: pd.DataFrame | None = None,
    daily_estimation_nav: pd.DataFrame | None = None,
    corporate_actions=(),
    account_distribution_policy="cash",
    contributions=None,
    rebalance_enabled=True,
    rebalance_band=0.02,
    group_rebalance_trim_mode=None,
    simulation=None,
    available_existing_cash=0.0,
    redemption_limits=None,
    min_purchase_amount=0.0,
    amount_step=0.01,
    rebalance_trim_mode="to_band",
):
    validate_strategy_params(
        strategy_mode=strategy_mode,
        estimation_window=estimation_window,
        minimum_cash_reserve=minimum_cash_reserve,
        enable_cvar_constraint=enable_cvar_constraint,
        cvar_confidence=cvar_confidence,
        cvar_limit=cvar_limit,
        enable_drawdown_constraint=enable_drawdown_constraint,
        max_drawdown_limit=max_drawdown_limit,
        risk_horizon_days=risk_horizon_days,
    )
    raw_h = initial_holdings or {}
    if not isinstance(raw_h, Mapping):
        raise ValueError("initial_holdings must be a mapping of asset code to amount")
    if (
        "RiskFree" not in df_nav.columns
        and "RiskFree" in raw_h
        and non_negative_number(raw_h["RiskFree"], "initial_holdings.RiskFree") > 0
    ):
        df_nav = df_nav.copy()
        df_nav["RiskFree"] = 1.0
    cols = list(df_nav.columns)
    init_h = validate_initial_holdings(raw_h, cols)
    selected = decompose_selected_weights(weights_dict, cols)
    norm_cats = normalize_asset_categories(cols, asset_categories)
    risky_w = selected["risky_weights"]
    risky_cols = list(risky_w.index)
    can_rf = "RiskFree" in df_nav.columns and (
        float(selected["base_risk_free_ratio"]) > 0 or init_h.get("RiskFree", 0.0) > 0
    )

    signal_nav = estimation_nav if estimation_nav is not None else df_nav
    ledger, book = init_simulation(
        df_nav.iloc[0],
        risky_cols,
        init_h,
        initial_cash,
        available_existing_cash,
        minimum_cash_reserve,
        simulation,
        include_rf=can_rf,
    )
    total_invested = sum(init_h.values()) + initial_cash + book.pending
    ext_flows = [(df_nav.index[0], total_invested)] if total_invested > 0 else []
    history = completed_returns(signal_nav, df_nav.index[-1])
    exit_set = {str(c) for c in (exit_fund_codes or ())}
    base_ctx = make_sim_ctx(
        rebalance_band=rebalance_band,
        redemption_limits=redemption_limits,
        buy_fees=buy_fee,
        sell_fees=sell_fee,
        investment_limits=fund_investment_limits,
        minimum_cash_reserve=minimum_cash_reserve,
        exit_fund_codes=exit_fund_codes,
        substitute_for=substitute_for,
        planning_period_days=planning_period_days,
        planned_purchase_days=planned_purchase_days,
        min_purchase_amount=min_purchase_amount,
        amount_step=amount_step,
        rebalance_enabled=rebalance_enabled,
        rebalance_trim_mode=group_rebalance_trim_mode or rebalance_trim_mode,
        reuse_settled_sale_proceeds=reuse_settled_sale_proceeds,
        allocation_method=execution_allocation_method,
    )
    port_h, attr_h, exec_h, cat_h, nav_h = {}, {}, {}, {}, {}

    for idx, (ts, nav_row) in enumerate(df_nav.iterrows()):
        contrib = (
            monthly_investment
            if contributions is None
            else float(contributions.get(ts, 0.0))
        )
        book.open()
        if idx > 0:
            ledger.process_actions(
                corporate_actions,
                df_nav.index[idx - 1],
                ts,
                daily_nav if daily_nav is not None else df_nav,
                account_distribution_policy,
            )
        cur_h, _ = valuate_holdings(ledger, nav_row, risky_cols)
        active_cov = [
            c
            for c in risky_cols
            if not (
                c in exit_set
                and cur_h[c] <= 1e-12
                and float(risky_w.get(c, 0.0)) <= 1e-12
            )
        ]
        total_invested += contrib
        if contrib > 0:
            ext_flows.append((ts, contrib))
        exe, _, _ = run_simulation_month(
            columns=cols,
            ledger=ledger,
            book=book,
            nav_row=nav_row,
            risky_codes=risky_cols,
            policy_id="fixed-weight",
            weights=weights_dict,
            as_of=ts,
            contrib=contrib,
            monthly_returns=history,
            ctx_kwargs={
                **base_ctx,
                "execution_covariance": build_execution_covariance(
                    signal_nav.loc[signal_nav.index < ts],
                    active_cov,
                    estimation_window=estimation_window,
                ),
            },
        )
        after_h, after_rf = valuate_holdings(ledger, nav_row, risky_cols)
        total_recv = ledger.total_receivables()
        exec_h[ts] = {
            **{
                k: getattr(exe, k)
                for k in (
                    "total_gross_buy",
                    "total_gross_sell",
                    "total_net_sell_proceeds",
                    "reused_sale_proceeds",
                    "cash_after",
                    "risk_free_after",
                    "accounting_error",
                )
            },
            "reusable_cash_after": book.cash,
            "carry_cash": book.carry,
            "authorize_settled_next_period": book.authorize,
            "pending_sale_proceeds": ledger.pending_sale_proceeds(),
            "pending_distribution_receivables": ledger.pending_distribution_receivables(),
            "total_receivables": total_recv,
            "allocation_diagnostics": dict(exe.allocation_diagnostics),
            "funds": {
                c: {k: getattr(f, k) for k in _EXEC_FUND_KEYS}
                for c, f in exe.funds.items()
            },
        }
        held = {**after_h, **({"RiskFree": after_rf} if can_rf else {})}
        attr_h[ts] = {**held, "Cash": ledger.cash, "PendingCash": total_recv}
        wealth = ledger.wealth(nav_row.to_dict())
        cat_h[ts] = {
            **calculate_exposure_metrics(
                held, total_wealth=wealth, asset_categories=norm_cats
            ),
            "cash_value": ledger.cash,
            "cash_exposure": ledger.cash / wealth if wealth > 0 else 0.0,
        }
        port_h[ts] = wealth
        nav_h[ts] = ledger.record(ts, nav_row.to_dict())

    return {
        **_unit_nav_backtest_summary(
            df_nav, port_h, nav_h, attr_h, ext_flows, total_invested
        ),
        "market_signal": "neutral",
        "allocation_signal": "neutral",
        "strategy_mode": strategy_mode,
        "optimizer_info": {"policy": "fixed_weight"},
        "effective_risky_weights": risky_w.to_dict(),
        "asset_categories": norm_cats,
        "unit_nav_history": _ym(nav_h),
        "execution": _ym(exec_h),
        "category_attribution": _ym(cat_h),
    }


def simulate_strategy_frontier(
    frontier_points,
    nav_adjusted,
    fund_fees,
    start_date,
    end_date,
    risk_free_rate,
    *,
    buy_fee=None,
    sell_fee=None,
    initial_lump_sum=0.0,
    monthly_investment=1000.0,
    **kwargs,
):
    points = []
    for pt in frontier_points:
        w = pt["weights"]
        res = backtest_fixed_target(
            nav_adjusted,
            w,
            monthly_investment,
            initial_holdings={c: initial_lump_sum * v for c, v in w.items() if v > 0},
            buy_fee=buy_fee or {},
            sell_fee=sell_fee or {},
            risk_free_rate=risk_free_rate or 0.0,
            **kwargs,
        )
        vals = pd.Series(
            res.get("unit_nav_history") or res.get("history", {}), dtype=float
        )
        if not vals.empty:
            vals.index = pd.to_datetime(vals.index)
            vals = vals.sort_index()
        rets = vals.pct_change().dropna()
        vol = float(rets.std(ddof=0) * np.sqrt(12)) if not rets.empty else 0.0
        points.append(
            {
                "risk": vol if np.isfinite(vol) else 0.0,
                "return": float(res["annualized_return"]),
                "max_drawdown": res["max_drawdown_nav"],
                "original_risk": pt["risk"],
                "weights": w,
                "effective_risky_weights": res.get("effective_risky_weights", {}),
                "policy": "fixed_weight",
            }
        )
    return points
