"""Batch 2 audit regression tests (#3, #4, #5, #6, #8, #9, #10, #11 & defensive boundaries)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from core.backtest import backtest_fixed_target
from core.data import (
    _build_money_fund_nav,
    _distribution_per_share,
    _get_fund_nav,
    _normalize_money_fund_history,
    get_fund_data,
)
from core.decision import (
    DecisionInput,
    ExecutionContext,
    PortfolioState,
    StrategySpec,
    decide,
    plan_month,
)
from core.domain import CorporateAction, ReturnQuality, SubstitutionGroup
from core.execution import execute_monthly_plan
from core.ledger import AccountUnitLedger
from core.market_data import build_market_snapshot
from core.performance import calculate_xirr
from core.risk import (
    calculate_cvar_diagnostics,
    calculate_cvar_loss,
    calculate_max_drawdown,
    cvar_tail_observation_count,
)
from core.walk_forward import evaluate_executable_walk_forward
from main import app

client = TestClient(app)


# ---------------------------------------------------------------------------
# #3: Substitution group low-turnover rebalancing & multi-asset QP cap
# ---------------------------------------------------------------------------


def test_substitution_group_exposure_constrains_buys_and_retains_substitute():
    """#3 low-turnover: A=60 + A_sub=40 already fills 100 of group target; new money fills group gap only."""
    result = plan_month(
        columns=["A", "A_sub", "B"],
        state=PortfolioState(holdings={"A": 60.0, "A_sub": 40.0, "B": 100.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "A_sub": 0.0, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=100.0,
            substitution_groups=(SubstitutionGroup("gA", "A", ("A_sub",)),),
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    # Total capital=300 -> group A target=150 (existing group=100, gap=50), B target=150 (gap=50).
    assert result.funds["A"].gross_buy == pytest.approx(50.0)
    assert result.funds["B"].gross_buy == pytest.approx(50.0)
    assert result.funds["A_sub"].gross_sell == pytest.approx(0.0)
    assert result.funds["A_sub"].gross_buy == pytest.approx(0.0)


def test_substitution_group_on_target_does_not_sell_substitute_when_primary_reopens():
    """#3 low-turnover: A=0, A_sub=1000, B=1000 (targets 1000/1000) -> within_band, sell 0."""
    result = plan_month(
        columns=["A", "A_sub", "B"],
        state=PortfolioState(
            holdings={"A": 0.0, "A_sub": 1000.0, "B": 1000.0}, cash=0.0
        ),
        strategy=StrategySpec("fixed", {"A": 0.5, "A_sub": 0.0, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            substitution_groups=(SubstitutionGroup("gA", "A", ("A_sub",)),),
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    assert result.funds["A_sub"].gross_sell == pytest.approx(0.0)
    assert result.funds["A"].gross_buy == pytest.approx(0.0)
    assert result.allocation_diagnostics["rebalancing"]["status"] == "within_band"


def test_overweight_substitution_group_trims_with_buffer_and_avoids_chatter():
    """#3 P2: trim_to_band lands at buffered midpoint (1050) so a +1/+20 move next month does not re-sell."""
    common_state = PortfolioState(
        holdings={"A": 600.0, "A_sub": 600.0, "B": 800.0}, cash=0.0
    )
    strategy = StrategySpec("fixed", {"A": 0.5, "A_sub": 0.0, "B": 0.5})
    common_ctx = dict(
        monthly_budget=0.0,
        substitution_groups=(SubstitutionGroup("gA", "A", ("A_sub",)),),
        sell_fees={"A": 0.01, "A_sub": 0.001},
        rebalance_enabled=True,
        rebalance_band=0.05,  # 5% of 2000 = 100 outer band -> buffered landing = 1050
    )

    to_band = plan_month(
        columns=["A", "A_sub", "B"],
        state=common_state,
        strategy=strategy,
        context=ExecutionContext(**common_ctx, group_rebalance_trim_mode="to_band"),
        as_of=date(2026, 9, 19),
    )
    # Group A is 1200 vs buffered landing 1050 -> trims ~150 from lower-fee A_sub only.
    assert to_band.funds["A_sub"].gross_sell == pytest.approx(150.0, abs=0.05)
    assert to_band.funds["A"].gross_sell == pytest.approx(0.0)
    assert to_band.allocation_diagnostics["rebalancing"]["group_policy"] == (
        "low_turnover_to_band"
    )
    assert to_band.allocation_diagnostics["rebalancing"][
        "group_trim_landing_ratio"
    ] == pytest.approx(0.5)

    # Consecutive second month: execute Month 1 (A=600, A_sub=450, B=949.85), then A rises +1 (and +20).
    next_month = plan_month(
        columns=["A", "A_sub", "B"],
        state=PortfolioState(
            holdings={"A": 620.0, "A_sub": 450.0, "B": 950.0}, cash=0.0
        ),
        strategy=strategy,
        context=ExecutionContext(**common_ctx, group_rebalance_trim_mode="to_band"),
        as_of=date(2026, 10, 19),
    )
    assert next_month.funds["A"].gross_sell == pytest.approx(0.0)
    assert next_month.funds["A_sub"].gross_sell == pytest.approx(0.0)
    assert next_month.allocation_diagnostics["rebalancing"]["status"] == "within_band"

    to_target = plan_month(
        columns=["A", "A_sub", "B"],
        state=common_state,
        strategy=strategy,
        context=ExecutionContext(**common_ctx, group_rebalance_trim_mode="to_target"),
        as_of=date(2026, 9, 19),
    )
    # Trim-to-target sells ~200 from lower-fee A_sub to return group to ~1000.
    assert to_target.funds["A_sub"].gross_sell == pytest.approx(200.0, abs=0.5)
    assert to_target.funds["A"].gross_sell == pytest.approx(0.0)
    assert to_band.funds["A_sub"].gross_sell < to_target.funds["A_sub"].gross_sell


def test_rebalance_sale_proceeds_can_be_absorbed_by_qualified_substitute():
    """#3 P1 review counterexample: B=1000, A limit=0, S qualified substitute, new=0 -> sell B 500, buy S 500."""
    cov = pd.DataFrame(
        [
            [0.0400, 0.0390, 0.0000],
            [0.0390, 0.0400, 0.0000],
            [0.0000, 0.0000, 0.0400],
        ],
        index=["A", "S", "B"],
        columns=["A", "S", "B"],
    )
    result = plan_month(
        columns=["A", "S", "B"],
        state=PortfolioState(holdings={"A": 0.0, "S": 0.0, "B": 1000.0}, cash=0.0),
        strategy=StrategySpec("fixed", {"A": 0.5, "S": 0.0, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            investment_limits={"A": {"monthly_limit": 0.0}},
            substitution_groups=(SubstitutionGroup("gA", "A", ("S",)),),
            allocation_method="constrained_tracking",
            execution_covariance=cov,
            rebalance_enabled=True,
            rebalance_band=0.02,
        ),
        as_of=date(2026, 9, 19),
    )

    # Optimal QP substitute hedge ratio is cov(A,S)/var(S) = 0.039/0.040 = 0.975 -> 487.50,
    # and the rounded-sale back-solver trims B's sale from 500 down to 487.50 so zero cash is stranded.
    assert result.funds["B"].gross_sell == pytest.approx(487.5)
    assert result.pending_sale_proceeds == pytest.approx(487.5)
    rebal = result.allocation_diagnostics["rebalancing"]
    assert rebal["status"] == "rebalance_planned"
    assert rebal["conditional_buys_after_settlement"] == {"S": pytest.approx(487.5)}


def test_backtest_compares_group_trim_to_band_vs_to_target_over_multi_month_path():
    """#3 P2: group_rebalance_trim_mode wired into backtest_fixed_target shows lower turnover for to_band."""
    dates = pd.date_range("2025-01-31", periods=4, freq="ME")
    # Group A starts overweight (A=600, A_sub=600 vs B=800); A rises modestly in Month 2.
    nav = pd.DataFrame(
        {
            "A": [1.0, 1.02, 1.03, 1.03],
            "A_sub": [1.0, 1.02, 1.03, 1.03],
            "B": [1.0, 1.0, 1.0, 1.0],
        },
        index=dates,
    )
    common = dict(
        df_nav=nav,
        weights_dict={"A": 0.5, "A_sub": 0.0, "B": 0.5},
        monthly_investment=0.0,
        initial_holdings={"A": 600.0, "A_sub": 600.0, "B": 800.0},
        substitute_for={"A_sub": "A"},
        rebalance_enabled=True,
        rebalance_band=0.05,
    )
    res_band = backtest_fixed_target(**common, group_rebalance_trim_mode="to_band")
    res_target = backtest_fixed_target(**common, group_rebalance_trim_mode="to_target")

    band_sells = sum(
        step["total_gross_sell"] for step in res_band["execution"].values()
    )
    target_sells = sum(
        step["total_gross_sell"] for step in res_target["execution"].values()
    )
    assert band_sells > 0
    assert band_sells < target_sells


def test_explicit_exit_and_reserve_repair_keep_priority_over_group_policy():
    """#3 priority: explicit exit of substitute still sells it even when group is on target."""
    result = plan_month(
        columns=["A", "A_sub", "B"],
        state=PortfolioState(
            holdings={"A": 0.0, "A_sub": 1000.0, "B": 1000.0}, cash=0.0
        ),
        strategy=StrategySpec("fixed", {"A": 0.5, "A_sub": 0.0, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            allow_sales=True,
            exit_fund_codes=("A_sub",),
            substitution_groups=(SubstitutionGroup("gA", "A", ("A_sub",)),),
            rebalance_enabled=True,
        ),
        as_of=date(2026, 9, 19),
    )
    assert result.funds["A_sub"].gross_sell == pytest.approx(1000.0)


def test_constrained_tracking_qp_uses_substitute_even_when_other_strategic_fills_aggregate():
    """#3 multi-asset counterexample: uncapped B must not zero out A_sub via static remaining_aggregate."""
    cov = pd.DataFrame(
        [
            [0.0400, 0.0000, 0.0000, 0.0390],
            [0.0000, 0.0400, 0.0000, 0.0000],
            [0.0000, 0.0000, 0.0100, 0.0000],
            [0.0390, 0.0000, 0.0000, 0.0400],
        ],
        index=["A", "B", "C", "A_sub"],
        columns=["A", "B", "C", "A_sub"],
    )
    result = execute_monthly_plan(
        fund_codes=["A", "B", "C", "A_sub"],
        current_holdings={"A": 0.0, "B": 0.0, "C": 4000.0, "A_sub": 0.0},
        target_holdings={"A": 5000.0, "B": 5000.0, "C": 0.0, "A_sub": 0.0},
        target_weights={"A": 0.5, "B": 0.5, "C": 0.0, "A_sub": 0.0},
        current_cash=0.0,
        monthly_budget=6000.0,
        buy_fees={},
        sell_fees={},
        investment_limits={"A": {"monthly_limit": 1000.0}},
        timestamp=date(2026, 9, 19),
        allocation_method="constrained_tracking",
        execution_covariance=cov,
        substitute_for={"A_sub": "A"},
    )

    assert result.funds["A"].gross_buy == pytest.approx(1000.0)
    assert result.funds["A_sub"].gross_buy > 1500.0
    assert result.funds["B"].gross_buy < 4500.0
    assert result.total_gross_buy == pytest.approx(6000.0, abs=0.05)
    assert (
        result.allocation_diagnostics["tracking_error_after"]
        < result.allocation_diagnostics["tracking_error_before"]
    )


# ---------------------------------------------------------------------------
# #4: RiskFree missing rate fallback, zero-target deviation & unspent budget split
# ---------------------------------------------------------------------------


def _verified_daily_df(codes: list[str]) -> pd.DataFrame:
    dates = pd.date_range("2025-01-31", periods=12, freq="ME")
    daily_dates = pd.bdate_range("2025-01-02", "2025-12-31")
    df = pd.DataFrame(
        {code: np.linspace(1.0, 1.12, len(dates)) for code in codes}, index=dates
    )
    daily_df = pd.DataFrame(
        {code: np.linspace(1.0, 1.12, len(daily_dates)) for code in codes},
        index=daily_dates,
    )
    df.attrs["daily_nav"] = daily_df.copy()
    df.attrs["daily_total_return"] = daily_df.copy()
    df.attrs["monthly_total_return"] = df.copy()
    df.attrs["corporate_actions"] = ()
    df.attrs["return_quality"] = {
        code: ReturnQuality(status="verified", corporate_action_coverage_complete=True)
        for code in codes
    }
    return df


def test_explicit_riskfree_weight_without_rate_plans_trades_and_marks_risk_unavailable(
    monkeypatch,
):
    """#4 (1): Missing risk_free_rate with explicit positive RiskFree weight must not 400 or fake zero risk."""
    nav = _verified_daily_df(["A"])
    monkeypatch.setattr(
        "api.routes.get_fund_data", lambda *a, **k: (nav.copy(), {"A": "Fund A"}, [])
    )

    resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 0.5, "RiskFree": 0.5},
            "current_holdings": {"A": 0.0, "RiskFree": 0.0},
            "current_cash": 0.0,
            "monthly_budget": 100.0,
            "risk_free_rate": None,
            "rebalance_enabled": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    advice = {row["code"]: row for row in body["fund_advice"]}
    assert advice["A"]["amount"] == pytest.approx(50.0)
    assert advice["RiskFree"]["amount"] == pytest.approx(50.0)
    assert advice["Cash"]["executable_holding"] == pytest.approx(0.0)
    # Risk must honestly be unavailable rather than fabricating zero-risk constant returns.
    assert body["projected_account_risk"]["status"] == "unavailable"
    assert body["projected_account_risk"]["cvar_loss"] is None
    assert any("RiskFree" in w or "无风险利率" in w for w in body["warnings"])


def test_zero_target_residual_riskfree_is_reported_in_target_deviations(monkeypatch):
    """#4 (2): Residual RiskFree=0.03 with target weight 0 must fail target_reached."""
    nav = _verified_daily_df(["A"])
    nav["RiskFree"] = 1.0
    nav.attrs["daily_nav"]["RiskFree"] = 1.0
    nav.attrs["daily_total_return"]["RiskFree"] = 1.0
    nav.attrs["monthly_total_return"]["RiskFree"] = 1.0
    nav.attrs["return_quality"]["RiskFree"] = ReturnQuality(
        status="verified", corporate_action_coverage_complete=True
    )
    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"A": "Fund A", "RiskFree": "RF"}, []),
    )

    resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 1.0},
            "current_holdings": {"A": 100.0, "RiskFree": 0.03},
            "current_cash": 0.0,
            "monthly_budget": 0.0,
            "risk_free_rate": 0.02,
            "rebalance_enabled": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["target_deviations"]["RiskFree"] == pytest.approx(0.03)
    assert body["target_reached"] is False


def test_unspent_budget_separates_risky_allocator_from_account_after_riskfree_buy():
    """#4 (3): Buying A=50 and RiskFree=50 with Cash=0 reports account_unspent_budget=0."""
    result = execute_monthly_plan(
        fund_codes=["A"],
        current_holdings={"A": 0.0},
        target_holdings={"A": 50.0},
        target_weights={"A": 1.0},
        current_cash=0.0,
        monthly_budget=100.0,
        current_risk_free=0.0,
        target_risk_free=50.0,
        target_cash=0.0,
        target_has_risk_free=True,
        buy_fees={},
        sell_fees={},
        investment_limits={},
        timestamp=date(2026, 9, 19),
    )

    assert result.funds["A"].gross_buy == pytest.approx(50.0)
    assert result.risk_free_gross_buy == pytest.approx(50.0)
    assert result.cash_after == pytest.approx(0.0)
    diag = result.allocation_diagnostics
    assert diag["account_unspent_budget"] == pytest.approx(0.0)
    assert diag["unspent_budget"] == pytest.approx(0.0)
    assert diag["risky_allocator_unspent_budget"] == pytest.approx(50.0)
    assert diag["unspent_reason"] is None


# ---------------------------------------------------------------------------
# #5: PendingCash opening / change / ending three-column reconciliation
# ---------------------------------------------------------------------------


def test_pending_cash_row_reconciles_opening_change_and_ending_balance(monkeypatch):
    """#5: Existing pending=20 with no new sales shows current=20, amount=0, ending=20."""
    nav = _verified_daily_df(["A"])
    monkeypatch.setattr(
        "api.routes.get_fund_data", lambda *a, **k: (nav.copy(), {"A": "Fund A"}, [])
    )

    resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 1.0},
            "current_holdings": {"A": 100.0},
            "current_cash": 10.0,
            "pending_sale_proceeds": 20.0,
            "monthly_budget": 0.0,
            "rebalance_enabled": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    advice = {row["code"]: row for row in body["fund_advice"]}
    assert advice["PendingCash"]["current_holding"] == pytest.approx(20.0)
    assert advice["PendingCash"]["amount"] == pytest.approx(0.0)
    assert advice["PendingCash"]["executable_holding"] == pytest.approx(20.0)
    total_opening = sum(row["current_holding"] for row in body["fund_advice"])
    assert total_opening == pytest.approx(130.0)


# ---------------------------------------------------------------------------
# #6: Separate UTC snapshot timestamp from Shanghai business date
# ---------------------------------------------------------------------------


def test_planned_purchase_dates_use_shanghai_business_date_while_preserving_utc_as_of(
    monkeypatch,
):
    """#6: At 17:00 UTC (01:00 next day Shanghai), Shanghai window accepts local today & rejects local yesterday."""
    nav = _verified_daily_df(["A"])
    monkeypatch.setattr(
        "api.routes.get_fund_data", lambda *a, **k: (nav.copy(), {"A": "Fund A"}, [])
    )
    # 2026-09-19 17:00:00 UTC == 2026-09-20 01:00:00 Asia/Shanghai
    fixed_utc_now = pd.Timestamp("2026-09-19T17:00:00Z")
    original_now = pd.Timestamp.now

    def fake_now(tz=None):
        if tz == "UTC":
            return fixed_utc_now
        return original_now(tz=tz)

    monkeypatch.setattr("api.routes.pd.Timestamp.now", staticmethod(fake_now))

    # Valid under Shanghai business date 2026-09-20 (30-day window: 2026-09-20 .. 2026-10-19)
    ok_resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 1.0},
            "current_holdings": {"A": 100.0},
            "monthly_budget": 100.0,
            "planning_period_days": 30,
            "planned_purchase_dates": ["2026-09-20", "2026-10-19"],
            "rebalance_enabled": False,
        },
    )
    assert ok_resp.status_code == 200

    # Shanghai yesterday (2026-09-19) must be rejected even though UTC date is still 2026-09-19.
    bad_resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 1.0},
            "current_holdings": {"A": 100.0},
            "monthly_budget": 100.0,
            "planning_period_days": 30,
            "planned_purchase_dates": ["2026-09-19"],
            "rebalance_enabled": False,
        },
    )
    assert bad_resp.status_code == 400


def test_current_recommendation_with_real_get_fund_data_does_not_reject_fresh_snapshot(
    monkeypatch,
):
    """#6 P0 review counterexample: real get_fund_data timestamps available_at during fetch -> HTTP 200."""
    dates = pd.bdate_range("2025-01-02", "2026-01-30")
    nav_series = pd.Series(
        np.linspace(1.0, 1.15, len(dates)), index=dates, name="单位净值"
    )
    nav_series.attrs["corporate_actions"] = ()
    nav_series.attrs["return_quality"] = ReturnQuality(
        status="verified", corporate_action_coverage_complete=True
    )
    nav_series.attrs["corporate_action_source_responses"] = {}

    fund_list = pd.DataFrame(
        {"基金简称": ["Fund 000001"], "基金类型": ["股票型"]}, index=["000001"]
    )
    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data._get_fund_nav", lambda code, ft: nav_series.copy())

    resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["000001"],
            "weights": {"000001": 1.0},
            "current_holdings": {"000001": 0.0},
            "current_cash": 0.0,
            "monthly_budget": 100.0,
        },
    )
    assert resp.status_code == 200
    advice = {row["code"]: row for row in resp.json()["fund_advice"]}
    assert advice["000001"]["amount"] == pytest.approx(100.0)

    # Genuine future snapshot (available_at = now + 1 hour) must still be rejected with HTTP 400.
    real_get_fund_data = get_fund_data

    def future_get_fund_data(*args, **kwargs):
        df, names, warnings = real_get_fund_data(*args, **kwargs)
        snap = df.attrs["market_snapshot"]
        future_ts = pd.Timestamp.now(tz="UTC") + pd.Timedelta(hours=1)
        object.__setattr__(snap, "available_at", {"000001": future_ts})
        return df, names, warnings

    monkeypatch.setattr("api.routes.get_fund_data", future_get_fund_data)
    future_resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["000001"],
            "weights": {"000001": 1.0},
            "current_holdings": {"000001": 0.0},
            "monthly_budget": 100.0,
        },
    )
    assert future_resp.status_code == 400


def test_group_target_reached_reported_alongside_per_fund_deviations(monkeypatch):
    """#3 P2 review counterexample: A=60, S=40, B=100 -> per-fund deviations kept AND group_target_reached=True."""
    nav = _verified_daily_df(["A", "S", "B"])
    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"A": "A", "S": "S", "B": "B"}, []),
    )

    resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "S", "B"],
            "weights": {"A": 0.5, "S": 0.0, "B": 0.5},
            "substitute_for": {"S": "A"},
            "current_holdings": {"A": 60.0, "S": 40.0, "B": 100.0},
            "current_cash": 0.0,
            "monthly_budget": 0.0,
            "rebalance_enabled": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["target_deviations"]["A"] == pytest.approx(-40.0)
    assert body["target_deviations"]["S"] == pytest.approx(40.0)
    assert body["target_reached"] is False
    assert body["group_target_deviations"] == {
        "A": pytest.approx(0.0),
        "B": pytest.approx(0.0),
    }
    assert body["group_target_reached"] is True


# ---------------------------------------------------------------------------
# #8: Dividend parsing ("每份派现金", per-row isolation, no date cross-filling)
# ---------------------------------------------------------------------------


def test_dividend_parser_supports_per_single_share_and_isolates_bad_rows(monkeypatch):
    """#8: '每份派现金' parses, one bad row does not abort later rows, missing dates are not cross-filled."""
    assert _distribution_per_share({"每份分红": "每份派现金0.0500元"}) == pytest.approx(
        0.05
    )

    dates = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"])
    frames = {
        "单位净值走势": pd.DataFrame(
            {"净值日期": dates, "单位净值": [1.0, 0.95, 0.95, 0.96]}
        ),
        "累计净值走势": pd.DataFrame(
            {"净值日期": dates, "累计净值": [1.0, 1.0, 1.0, 1.01]}
        ),
        "分红送配详情": pd.DataFrame(
            [
                {
                    "权益登记日": "2026-01-05",
                    "除息日": "2026-01-06",
                    "每份分红": "坏格式",
                    "分红发放日": "2026-01-07",
                },
                {
                    "权益登记日": "2026-01-05",
                    "除息日": "2026-01-06",
                    "每份分红": "每份派现金0.0500元",
                    "分红发放日": "",
                },
                {
                    "权益登记日": "2026-01-07",
                    "除息日": "",
                    "每份分红": "每份派现金0.0200元",
                    "分红发放日": "2026-01-08",
                },
            ]
        ),
        "拆分详情": pd.DataFrame(),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames[indicator].copy(),
    )

    nav = _get_fund_nav("000010", "债券")
    actions = nav.attrs["corporate_actions"]
    quality = nav.attrs["return_quality"]

    # Row 1 survived despite row 0 failing; row 2 was skipped because ex_date was missing (no cross-fill).
    assert len(actions) == 1
    assert actions[0].cash_per_share == pytest.approx(0.05)
    assert actions[0].ex_date == pd.Timestamp("2026-01-06")
    assert actions[0].payment_date is None  # empty string NOT cross-filled from ex_date
    assert quality.status == "partial"
    assert quality.corporate_action_coverage_complete is False
    assert any("row 0" in w for w in quality.warnings)
    assert any("row 2" in w and "missing ex_date" in w for w in quality.warnings)


def test_single_dividend_missing_payment_or_record_date_degrades_quality_and_blocks_ledger(
    monkeypatch,
):
    """#8 P1 review counterexample: missing payment_date OR record_date alone must be partial & block replay."""
    dates = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07"])
    base_frames = {
        "单位净值走势": pd.DataFrame(
            {"净值日期": dates, "单位净值": [1.0, 0.95, 0.96]}
        ),
        "累计净值走势": pd.DataFrame({"净值日期": dates, "累计净值": [1.0, 1.0, 1.01]}),
        "拆分详情": pd.DataFrame(),
    }

    # Case 1: Only payment_date missing
    frames_no_pay = {
        **base_frames,
        "分红送配详情": pd.DataFrame(
            [
                {
                    "权益登记日": "2026-01-05",
                    "除息日": "2026-01-06",
                    "每份分红": "每份派现金0.0500元",
                    "分红发放日": "",
                }
            ]
        ),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames_no_pay[indicator].copy(),
    )
    nav_no_pay = _get_fund_nav("000011", "债券")
    q_no_pay = nav_no_pay.attrs["return_quality"]
    assert q_no_pay.status == "partial"
    assert q_no_pay.corporate_action_coverage_complete is False
    assert any("missing payment_date" in w for w in q_no_pay.warnings)

    # Case 2: Only record_date missing -> partial AND ledger refuses to guess entitlement from ex_date
    frames_no_rec = {
        **base_frames,
        "分红送配详情": pd.DataFrame(
            [
                {
                    "权益登记日": "",
                    "除息日": "2026-01-06",
                    "每份分红": "每份派现金0.0500元",
                    "分红发放日": "2026-01-07",
                }
            ]
        ),
    }
    monkeypatch.setattr(
        "core.data.ak.fund_open_fund_info_em",
        lambda symbol, indicator: frames_no_rec[indicator].copy(),
    )
    nav_no_rec = _get_fund_nav("000012", "债券")
    q_no_rec = nav_no_rec.attrs["return_quality"]
    assert q_no_rec.status == "partial"
    assert q_no_rec.corporate_action_coverage_complete is False
    assert any("missing record_date" in w for w in q_no_rec.warnings)
    (action_no_rec,) = nav_no_rec.attrs["corporate_actions"]
    assert action_no_rec.record_date is None

    ledger = AccountUnitLedger.initialize({"000012": 100.0}, 0.0, {"000012": 1.0})
    prices = pd.DataFrame({"000012": [1.0, 0.95, 0.96]}, index=dates)
    with pytest.raises(ValueError, match="record/ex/payment"):
        ledger.process_actions(
            [action_no_rec], dates[0], dates[-1], prices, policy="cash"
        )


# ---------------------------------------------------------------------------
# #9: Money-fund reverse chronological order, exact duplicate dedup & conflict error
# ---------------------------------------------------------------------------


def test_money_fund_nav_sorts_before_compounding_dedups_exact_and_rejects_conflicts():
    """#9: Reverse-ordered rows compound forward; exact duplicates dedup; same-date conflicts raise."""
    unordered = pd.DataFrame(
        {
            "净值日期": ["2026-01-03", "2026-01-01", "2026-01-02", "2026-01-02"],
            "每万份收益": [1.0, 3.0, 2.0, 2.0],
        }
    )
    nav = _build_money_fund_nav(unordered)
    expected = pd.Series(
        [1.0003, 1.0003 * 1.0002, 1.0003 * 1.0002 * 1.0001],
        index=pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]),
    )
    assert nav.index.is_monotonic_increasing
    assert np.allclose(nav.to_numpy(), expected.to_numpy(), rtol=0, atol=1e-12)

    conflicting = pd.DataFrame(
        {
            "净值日期": ["2026-01-02", "2026-01-02"],
            "每万份收益": [2.0, 2.5],
        }
    )
    with pytest.raises(ValueError, match="同日冲突"):
        _build_money_fund_nav(conflicting)

    with pytest.raises(ValueError, match="同日冲突"):
        _normalize_money_fund_history(
            [
                {
                    "FSRQ": "2026-01-02",
                    "DWJZ": "2.0",
                    "LJJZ": "2.0",
                    "SGZT": "开放申购",
                    "SHZT": "开放赎回",
                },
                {
                    "FSRQ": "2026-01-02",
                    "DWJZ": "2.5",
                    "LJJZ": "2.0",
                    "SGZT": "开放申购",
                    "SHZT": "开放赎回",
                },
            ]
        )


# ---------------------------------------------------------------------------
# #10: Synthetic RiskFree unified calendar-day / 365.25 convention
# ---------------------------------------------------------------------------


def test_synthetic_risk_free_uses_unified_calendar_day_compounding():
    """#10: Daily and monthly RiskFree agree on every month-end and match actual days / 365.25."""
    df, _, _ = get_fund_data([], "2025-01-01", "2026-01-01", risk_free_rate=0.03)
    daily_rf = df.attrs["daily_total_return"]["RiskFree"]
    monthly_rf = df.attrs["monthly_total_return"]["RiskFree"]

    # Over 1 full year (~365 calendar days), compound return is ~3.00%, not ~3.11%.
    annual_growth = float(daily_rf.iloc[-1] / daily_rf.iloc[0] - 1.0)
    assert annual_growth == pytest.approx(0.03, abs=0.0005)
    # Monthly account NAV and resampled monthly total return match identically.
    assert np.allclose(
        df["RiskFree"].to_numpy(), monthly_rf.reindex(df.index).to_numpy(), atol=1e-12
    )


# ---------------------------------------------------------------------------
# #11: Same-day XIRR, all-zero max drawdown, and exact empirical CVaR
# ---------------------------------------------------------------------------


def test_xirr_returns_none_for_same_day_zero_sum_cash_flows():
    """#11: Same-day -100/+100 has zero time span and must return None, not +450%."""
    assert calculate_xirr([("2026-01-01", -100.0), ("2026-01-01", 100.0)]) is None


def test_max_drawdown_handles_all_zero_series_without_nan():
    """#11: All-zero series returns 0.0 instead of NaN."""
    mdd = calculate_max_drawdown(pd.Series([0.0, 0.0, 0.0]))
    assert mdd == 0.0
    assert np.isfinite(mdd)


def test_cvar_loss_uses_exact_empirical_tail_expectation_and_handles_boundaries():
    """#11: Exact Acerbi-Tasche tail mean on non-integer, exact-integer, <1 mass, and NaNs."""
    # N=21, alpha=0.95 -> q=1.05: (0.20 + 0.05 * 0.02) / 1.05
    returns_21 = pd.Series([-0.20, -0.02] + [0.0] * 19)
    assert calculate_cvar_loss(returns_21, 0.95) == pytest.approx(
        (0.20 + 0.05 * 0.02) / 1.05
    )

    # Exact quantile boundary N=20, alpha=0.95 -> q=1.0: L_(1) = 0.20
    returns_20 = pd.Series([-0.20, -0.02] + [0.0] * 18)
    assert calculate_cvar_loss(returns_20, 0.95) == pytest.approx(0.20)

    # Exact quantile boundary N=40, alpha=0.95 -> q=2.0: (0.20 + 0.02) / 2 = 0.11
    returns_40 = pd.Series([-0.20, -0.02] + [0.0] * 38)
    assert calculate_cvar_loss(returns_40, 0.95) == pytest.approx(0.11)

    # Small sample N=10, alpha=0.95 -> q=0.5 < 1: L_(1) = 0.20
    returns_10 = pd.Series([-0.20, -0.02] + [0.0] * 8)
    assert calculate_cvar_loss(returns_10, 0.95) == pytest.approx(0.20)

    # NaNs dropped before computing N and q
    returns_with_nan = pd.Series([-0.20, np.nan, -0.02] + [0.0] * 18)
    assert calculate_cvar_loss(returns_with_nan, 0.95) == pytest.approx(0.20)

    # #11 P2 review counterexample: 80 effective obs at 95% -> exactly 4 tail obs (low < 5), not 5!
    assert cvar_tail_observation_count(80, 0.95) == 4
    assert cvar_tail_observation_count(100, 0.95) == 5
    diag_80 = calculate_cvar_diagnostics(
        pd.Series([-0.05] * 4 + [0.0] * 76),
        0.95,
        risk_horizon_days=21,
        minimum_tail_observations=5,
        observation_stride=1,
    )
    assert diag_80["cvar_effective_tail_count"] == 4
    assert diag_80["confidence_status"] == "low"


# ---------------------------------------------------------------------------
# Defensive boundaries: ledger reinvest date order & walk-forward empty frontier
# ---------------------------------------------------------------------------


def test_ledger_rejects_reinvest_confirmation_before_ex_date():
    ledger = AccountUnitLedger.initialize({"A": 100.0}, 0.0, {"A": 1.0})
    bad_action = CorporateAction(
        asset_code="A",
        kind="cash_distribution",
        record_date="2026-01-10",
        ex_date="2026-01-12",
        payment_date="2026-01-15",
        confirmation_date="2026-01-11",  # before ex_date!
        cash_per_share=0.1,
    )
    prices = pd.DataFrame(
        {"A": [1.0, 1.0, 1.0]},
        index=pd.to_datetime(["2026-01-01", "2026-01-11", "2026-01-31"]),
    )
    with pytest.raises(ValueError, match="invalid distribution event order"):
        ledger.process_actions(
            [bad_action],
            pd.Timestamp("2026-01-01"),
            pd.Timestamp("2026-01-31"),
            prices,
            policy="reinvest",
        )


def test_walk_forward_does_not_skip_month_returns_or_dividends_if_frontier_is_empty(
    monkeypatch,
):
    """Defensive: empty frontier falls back to equal_weight instead of skipping corporate actions."""
    dates = pd.date_range("2025-01-31", periods=6, freq="ME")
    nav = pd.DataFrame({"A": [1.0] * 6, "B": [1.0] * 6}, index=dates)
    monkeypatch.setattr(
        "core.walk_forward.calculate_efficient_frontier", lambda *a, **k: []
    )

    result = evaluate_executable_walk_forward(
        nav,
        {},
        monthly_investment=100.0,
        min_train_months=3,
    )
    # 6 dates with min_train_months=3 -> 3 evaluation months must all be recorded (none skipped).
    assert result["strategies"]["equal_weight_dca"]["observations"] == 3
    assert result["strategies"]["equal_weight_dca"]["final_wealth"] == pytest.approx(
        300.0
    )


# ---------------------------------------------------------------------------
# Batch 2 round-2 review regressions (3 P1 + 2 P2)
# ---------------------------------------------------------------------------


def test_exited_zero_holding_substitute_is_blocked_from_immediate_and_rebalance_buys():
    """P1: Zero-holding substitute in exit_fund_codes cannot be bought in Stage 1, rebalance LP, or Stage 2."""
    cov = pd.DataFrame(
        [
            [0.04, 0.039, 0.004],
            [0.039, 0.04, 0.004],
            [0.004, 0.004, 0.04],
        ],
        index=["A", "S", "B"],
        columns=["A", "S", "B"],
    )
    for allow_sales in (True, False):
        # No new budget: B must NOT be sold to buy exited substitute S.
        no_budget = plan_month(
            columns=["A", "S", "B"],
            state=PortfolioState(holdings={"A": 0.0, "S": 0.0, "B": 1000.0}, cash=0.0),
            strategy=StrategySpec("fixed", {"A": 0.5, "S": 0.0, "B": 0.5}),
            context=ExecutionContext(
                monthly_budget=0.0,
                investment_limits={"A": {"monthly_limit": 0.0}},
                substitution_groups=(SubstitutionGroup("gA", "A", ("S",)),),
                allocation_method="constrained_tracking",
                execution_covariance=cov,
                rebalance_enabled=True,
                rebalance_band=0.02,
                allow_sales=allow_sales,
                exit_fund_codes=("S",),
            ),
            as_of=date(2026, 9, 19),
        )
        assert no_budget.funds["B"].gross_sell == pytest.approx(0.0)
        assert no_budget.funds["S"].gross_buy == pytest.approx(0.0)
        assert (
            no_budget.allocation_diagnostics["rebalancing"].get(
                "conditional_buys_after_settlement"
            )
            is None
        )

        # With new budget=100: S must NOT be bought immediately either; cash retains 100.
        with_budget = plan_month(
            columns=["A", "S", "B"],
            state=PortfolioState(holdings={"A": 0.0, "S": 0.0, "B": 1000.0}, cash=0.0),
            strategy=StrategySpec("fixed", {"A": 0.5, "S": 0.0, "B": 0.5}),
            context=ExecutionContext(
                monthly_budget=100.0,
                investment_limits={"A": {"monthly_limit": 0.0}},
                substitution_groups=(SubstitutionGroup("gA", "A", ("S",)),),
                allocation_method="constrained_tracking",
                execution_covariance=cov,
                rebalance_enabled=True,
                rebalance_band=0.02,
                allow_sales=allow_sales,
                exit_fund_codes=("S",),
            ),
            as_of=date(2026, 9, 19),
        )
        assert with_budget.funds["S"].gross_buy == pytest.approx(0.0)
        assert with_budget.funds["B"].gross_sell == pytest.approx(0.0)
        assert with_budget.cash_after == pytest.approx(100.0)

    # Another non-exited qualified substitute S2 retains receiving capacity.
    cov_two = pd.DataFrame(
        [
            [0.04, 0.039, 0.039, 0.0],
            [0.039, 0.04, 0.038, 0.0],
            [0.039, 0.038, 0.04, 0.0],
            [0.0, 0.0, 0.0, 0.04],
        ],
        index=["A", "S", "S2", "B"],
        columns=["A", "S", "S2", "B"],
    )
    with_alt = plan_month(
        columns=["A", "S", "S2", "B"],
        state=PortfolioState(
            holdings={"A": 0.0, "S": 0.0, "S2": 0.0, "B": 1000.0}, cash=0.0
        ),
        strategy=StrategySpec("fixed", {"A": 0.5, "S": 0.0, "S2": 0.0, "B": 0.5}),
        context=ExecutionContext(
            monthly_budget=0.0,
            investment_limits={"A": {"monthly_limit": 0.0}},
            substitution_groups=(SubstitutionGroup("gA", "A", ("S", "S2")),),
            allocation_method="constrained_tracking",
            execution_covariance=cov_two,
            rebalance_enabled=True,
            rebalance_band=0.02,
            allow_sales=True,
            exit_fund_codes=("S",),
        ),
        as_of=date(2026, 9, 19),
    )
    assert with_alt.funds["B"].gross_sell == pytest.approx(487.50, abs=0.05)
    assert with_alt.funds["S"].gross_buy == pytest.approx(0.0)
    cond = with_alt.allocation_diagnostics["rebalancing"][
        "conditional_buys_after_settlement"
    ]
    assert "S" not in cond
    assert cond["S2"] == pytest.approx(487.50, abs=0.05)


def test_unverified_substitute_cannot_trigger_rebalance_sales_in_api_or_decide(
    monkeypatch,
):
    """P1: Partial/incomplete-coverage substitute S must not trigger rebalance sales via API or decide()."""
    dates = pd.date_range("2024-01-31", periods=15, freq="ME")
    rng = np.random.default_rng(7)
    r_a = rng.normal(0.01, 0.04, size=len(dates) - 1)
    r_s = 0.98 * r_a + rng.normal(0.0, 0.002, size=len(dates) - 1)
    r_b = rng.normal(0.005, 0.03, size=len(dates) - 1)
    nav = pd.DataFrame(
        {
            "A": np.concatenate([[1.0], np.cumprod(1.0 + r_a)]),
            "S": np.concatenate([[1.0], np.cumprod(1.0 + r_s)]),
            "B": np.concatenate([[1.0], np.cumprod(1.0 + r_b)]),
        },
        index=dates,
    )
    quality = {
        "A": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
        "B": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
        "S": ReturnQuality(status="partial", corporate_action_coverage_complete=False),
    }
    now_utc = pd.Timestamp.now(tz="UTC")
    snap = build_market_snapshot(
        price_series=nav,
        corporate_actions=(),
        return_quality=quality,
        source="test",
        fetched_at=now_utc,
        available_at={code: now_utc for code in nav.columns},
    )
    nav.attrs["return_quality"] = quality
    nav.attrs["monthly_total_return"] = nav.copy()
    nav.attrs["market_snapshot"] = snap

    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"A": "A", "S": "S", "B": "B"}, []),
    )

    resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "S", "B"],
            "weights": {"A": 0.5, "S": 0.0, "B": 0.5},
            "substitute_for": {"S": "A"},
            "current_holdings": {"A": 0.0, "S": 0.0, "B": 1000.0},
            "current_cash": 0.0,
            "monthly_budget": 0.0,
            "fund_investment_limits": {"A": {"monthly_limit": 0.0}},
            "rebalance_enabled": True,
            "rebalance_band": 0.02,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["fallback_used"] is True
    advice = {item["code"]: item for item in body["fund_advice"]}
    assert advice["B"]["action"] == "Hold"
    assert advice["B"]["amount"] == pytest.approx(0.0)
    assert advice["S"]["amount"] == pytest.approx(0.0)
    assert body["rebalancing"].get("conditional_buys_after_settlement") is None

    # Verifiable trades under the confirmed target still execute cleanly (A buys 50, S buys 0, Cash gets 50).
    resp_budget = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "S", "B"],
            "weights": {"A": 0.5, "S": 0.0, "B": 0.5},
            "substitute_for": {"S": "A"},
            "current_holdings": {"A": 0.0, "S": 0.0, "B": 1000.0},
            "current_cash": 0.0,
            "monthly_budget": 100.0,
            "fund_investment_limits": {"A": {"monthly_limit": 50.0}},
            "rebalance_enabled": True,
            "rebalance_band": 0.02,
        },
    )
    assert resp_budget.status_code == 200
    body_b = resp_budget.json()
    advice_b = {item["code"]: item for item in body_b["fund_advice"]}
    assert advice_b["A"]["action"] == "Buy"
    assert advice_b["A"]["amount"] == pytest.approx(50.0)
    assert advice_b["S"]["amount"] == pytest.approx(0.0)
    assert advice_b["B"]["action"] == "Hold"
    assert body_b["projected_cash"] == pytest.approx(50.0)

    # Direct decide() call with hand-constructed covariance must also enforce the quality gate.
    cov = pd.DataFrame(
        [[0.04, 0.039, 0.004], [0.039, 0.04, 0.004], [0.004, 0.004, 0.04]],
        index=["A", "S", "B"],
        columns=["A", "S", "B"],
    )
    direct = decide(
        DecisionInput(
            as_of=now_utc,
            portfolio_state=PortfolioState(
                holdings={"A": 0.0, "S": 0.0, "B": 1000.0}, cash=0.0
            ),
            market_snapshot=snap,
            strategy_spec=StrategySpec("fixed", {"A": 0.5, "S": 0.0, "B": 0.5}),
            execution_context=ExecutionContext(
                monthly_budget=0.0,
                investment_limits={"A": {"monthly_limit": 0.0}},
                substitution_groups=(SubstitutionGroup("gA", "A", ("S",)),),
                allocation_method="constrained_tracking",
                execution_covariance=cov,
                rebalance_enabled=True,
                rebalance_band=0.02,
            ),
        )
    )
    assert direct.execution_plan.funds["B"].gross_sell == pytest.approx(0.0)
    assert direct.execution_plan.funds["S"].gross_buy == pytest.approx(0.0)
    assert "substitute_receiving_disabled_unverified_returns" in direct.warnings


def test_injecting_missing_risk_free_preserves_existing_snapshot_available_at(
    monkeypatch,
):
    """P1: Adding missing RiskFree column must not overwrite existing fund's future available_at."""
    dates = pd.date_range("2025-01-31", periods=13, freq="ME")
    nav = pd.DataFrame({"000001": np.linspace(1.0, 1.12, len(dates))}, index=dates)
    future_ts = pd.Timestamp.now(tz="UTC") + pd.Timedelta(hours=1)
    quality = {
        "000001": ReturnQuality(
            status="verified", corporate_action_coverage_complete=True
        )
    }
    snap = build_market_snapshot(
        price_series=nav,
        corporate_actions=(),
        return_quality=quality,
        source="akshare-test",
        fetched_at=future_ts,
        available_at={"000001": future_ts},
    )
    nav.attrs["return_quality"] = quality
    nav.attrs["monthly_total_return"] = nav.copy()
    nav.attrs["market_snapshot"] = snap

    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"000001": "Fund 000001"}, []),
    )

    resp_single = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["000001"],
            "weights": {"000001": 1.0},
            "current_holdings": {"000001": 0.0},
            "monthly_budget": 100.0,
        },
    )
    assert resp_single.status_code == 400

    resp_with_rf = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["000001"],
            "weights": {"000001": 0.5, "RiskFree": 0.5},
            "current_holdings": {"000001": 0.0},
            "monthly_budget": 100.0,
            "risk_free_rate": None,
        },
    )
    assert resp_with_rf.status_code == 400
    assert "not available as of decision time" in resp_with_rf.json()["detail"]


def test_ledger_skips_pre_window_historical_dividend_missing_record_date():
    """P2: Pre-window completed dividend (2020) missing record_date must not block 2025 replay."""
    ledger = AccountUnitLedger.initialize({"A": 100.0}, 0.0, {"A": 1.0})
    old_action = CorporateAction(
        asset_code="A",
        kind="cash_distribution",
        record_date=None,
        ex_date="2020-01-05",
        payment_date="2020-01-07",
        cash_per_share=0.05,
    )
    prices = pd.DataFrame(
        {"A": [1.0, 1.02]},
        index=pd.to_datetime(["2025-01-01", "2025-01-31"]),
    )
    ledger.process_actions(
        [old_action],
        pd.Timestamp("2025-01-01"),
        pd.Timestamp("2025-01-31"),
        prices,
        policy="cash",
    )
    assert ledger.shares["A"] == pytest.approx(100.0)
    assert ledger.cash == pytest.approx(0.0)

    # An in-window or straddling dividend missing record_date must still fail strictly.
    straddling = CorporateAction(
        asset_code="A",
        kind="cash_distribution",
        record_date=None,
        ex_date="2024-12-31",
        payment_date="2025-01-03",
        cash_per_share=0.05,
    )
    with pytest.raises(ValueError, match="record/ex/payment dates are required"):
        ledger.process_actions(
            [straddling],
            pd.Timestamp("2025-01-01"),
            pd.Timestamp("2025-01-31"),
            prices,
            policy="cash",
        )


def test_to_band_and_to_target_share_same_per_group_outer_trigger_condition():
    """P2: When group A is inside its 5% band (51% vs 50%) while C breaches band, neither mode sells group A."""
    common_ctx = dict(
        monthly_budget=0.0,
        substitution_groups=(SubstitutionGroup("gA", "A", ("S",)),),
        rebalance_enabled=True,
        rebalance_band=0.05,
    )
    state = PortfolioState(
        holdings={"A": 0.0, "S": 1020.0, "C": 800.0, "B": 180.0}, cash=0.0
    )
    strategy = StrategySpec("fixed", {"A": 0.5, "S": 0.0, "C": 0.25, "B": 0.25})

    res_band = plan_month(
        columns=["A", "S", "C", "B"],
        state=state,
        strategy=strategy,
        context=ExecutionContext(**common_ctx, group_rebalance_trim_mode="to_band"),
        as_of=date(2026, 9, 19),
    )
    res_target = plan_month(
        columns=["A", "S", "C", "B"],
        state=state,
        strategy=strategy,
        context=ExecutionContext(**common_ctx, group_rebalance_trim_mode="to_target"),
        as_of=date(2026, 9, 19),
    )

    assert res_band.funds["S"].gross_sell == pytest.approx(0.0)
    assert res_band.funds["A"].gross_sell == pytest.approx(0.0)
    assert res_band.funds["C"].gross_sell == pytest.approx(250.0, abs=0.05)

    assert res_target.funds["S"].gross_sell == pytest.approx(0.0)
    assert res_target.funds["A"].gross_sell == pytest.approx(0.0)
    assert res_target.funds["C"].gross_sell == pytest.approx(300.0, abs=0.05)


# ---------------------------------------------------------------------------
# Batch 2 round-3 review regressions (2 P1 + 1 P2)
# ---------------------------------------------------------------------------


def test_walk_forward_backtest_respects_exit_fund_codes_for_substitutes(monkeypatch):
    """Round-3 P1: Both fixed_target and walk_forward strategies must report 0 buys for exited substitute S."""
    dates = pd.date_range("2022-01-31", periods=48, freq="ME")
    rng = np.random.default_rng(17)
    r_a = rng.normal(0.008, 0.035, size=len(dates) - 1)
    r_s = 0.96 * r_a + rng.normal(0.0, 0.003, size=len(dates) - 1)
    r_b = rng.normal(0.006, 0.03, size=len(dates) - 1)
    nav = pd.DataFrame(
        {
            "A": np.concatenate([[1.0], np.cumprod(1.0 + r_a)]),
            "S": np.concatenate([[1.0], np.cumprod(1.0 + r_s)]),
            "B": np.concatenate([[1.0], np.cumprod(1.0 + r_b)]),
        },
        index=dates,
    )
    quality = {
        code: ReturnQuality(status="verified", corporate_action_coverage_complete=True)
        for code in nav.columns
    }
    nav.attrs["return_quality"] = quality
    nav.attrs["monthly_total_return"] = nav.copy()
    nav.attrs["daily_nav"] = nav.copy()
    nav.attrs["daily_total_return"] = nav.copy()

    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"A": "A", "S": "S", "B": "B"}, []),
    )

    resp = client.post(
        "/api/backtest_strategies",
        json={
            "fund_codes": ["A", "S", "B"],
            "weights": {"A": 0.5, "S": 0.0, "B": 0.5},
            "fund_fees": {},
            "start_date": "2022-01-31",
            "end_date": "2025-12-31",
            "substitute_for": {"S": "A"},
            "fund_investment_limits": {"A": {"monthly_limit": 0.0}},
            "exit_fund_codes": ["S"],
            "monthly_investment": 100.0,
            "include_walk_forward": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    fixed_s_buys = sum(
        float(period["funds"]["S"]["gross_buy"])
        for period in body["fixed_target"]["execution"].values()
    )
    assert fixed_s_buys == pytest.approx(0.0)

    wf = body["walk_forward"]
    assert wf["status"] == "ok"
    for name in ("equal_weight_dca", "fixed_weight_dca", "full_strategy"):
        summary = wf["strategies"][name]
        assert summary["total_substitute_purchases"] == pytest.approx(0.0)
        assert all(
            entry["actual_basket_weights"]["S"] == pytest.approx(0.0)
            for entry in summary["data_access_audit"]
        )
    assert wf["allocation_ablation"]["baseline"][
        "total_substitute_purchases"
    ] == pytest.approx(0.0)
    assert wf["allocation_ablation"]["candidate"][
        "total_substitute_purchases"
    ] == pytest.approx(0.0)


def test_exited_zero_holding_unverified_substitute_does_not_block_qualified_substitute(
    monkeypatch,
):
    """Round-3 P1: Adding exited 0-holding partial X must not block qualified substitute S."""
    dates = pd.date_range("2024-01-31", periods=15, freq="ME")
    rng = np.random.default_rng(23)
    r_a = rng.normal(0.01, 0.04, size=len(dates) - 1)
    r_s = 0.98 * r_a + rng.normal(0.0, 0.002, size=len(dates) - 1)
    r_x = 0.95 * r_a + rng.normal(0.0, 0.005, size=len(dates) - 1)
    r_b = rng.normal(0.005, 0.03, size=len(dates) - 1)
    nav = pd.DataFrame(
        {
            "A": np.concatenate([[1.0], np.cumprod(1.0 + r_a)]),
            "S": np.concatenate([[1.0], np.cumprod(1.0 + r_s)]),
            "X": np.concatenate([[1.0], np.cumprod(1.0 + r_x)]),
            "B": np.concatenate([[1.0], np.cumprod(1.0 + r_b)]),
        },
        index=dates,
    )
    quality = {
        "A": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
        "S": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
        "X": ReturnQuality(status="partial", corporate_action_coverage_complete=False),
        "B": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
    }
    now_utc = pd.Timestamp.now(tz="UTC")
    snap = build_market_snapshot(
        price_series=nav,
        corporate_actions=(),
        return_quality=quality,
        source="test",
        fetched_at=now_utc,
        available_at={code: now_utc for code in nav.columns},
    )
    nav.attrs["return_quality"] = quality
    nav.attrs["monthly_total_return"] = nav.copy()
    nav.attrs["market_snapshot"] = snap

    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"A": "A", "S": "S", "X": "X", "B": "B"}, []),
    )

    resp = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "S", "X", "B"],
            "weights": {"A": 0.5, "S": 0.0, "X": 0.0, "B": 0.5},
            "substitute_for": {"S": "A", "X": "A"},
            "current_holdings": {"A": 0.0, "S": 0.0, "X": 0.0, "B": 1000.0},
            "current_cash": 0.0,
            "monthly_budget": 100.0,
            "fund_investment_limits": {"A": {"monthly_limit": 0.0}},
            "exit_fund_codes": ["X"],
            "rebalance_enabled": True,
            "rebalance_band": 0.02,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    advice = {item["code"]: item for item in body["fund_advice"]}
    assert advice["S"]["action"] == "Buy"
    assert advice["S"]["amount"] == pytest.approx(100.0)
    assert advice["B"]["action"] == "Sell"
    assert advice["B"]["amount"] > 300.0
    assert advice["X"]["action"] == "Hold"
    assert advice["X"]["amount"] == pytest.approx(0.0)
    assert body["rebalancing"]["conditional_buys_after_settlement"]["S"] > 300.0
    assert "X" not in body["rebalancing"]["conditional_buys_after_settlement"]

    # Direct decide() with full 4-asset covariance must behave identically.
    cov_full = nav.pct_change().dropna().cov()
    direct_ok = decide(
        DecisionInput(
            as_of=now_utc,
            portfolio_state=PortfolioState(
                holdings={"A": 0.0, "S": 0.0, "X": 0.0, "B": 1000.0}, cash=0.0
            ),
            market_snapshot=snap,
            strategy_spec=StrategySpec(
                "fixed", {"A": 0.5, "S": 0.0, "X": 0.0, "B": 0.5}
            ),
            execution_context=ExecutionContext(
                monthly_budget=100.0,
                investment_limits={"A": {"monthly_limit": 0.0}},
                substitution_groups=(SubstitutionGroup("gA", "A", ("S", "X")),),
                allocation_method="constrained_tracking",
                execution_covariance=cov_full,
                rebalance_enabled=True,
                rebalance_band=0.02,
                allow_sales=True,
                exit_fund_codes=("X",),
            ),
        )
    )
    assert direct_ok.execution_plan.funds["S"].gross_buy == pytest.approx(100.0)
    assert direct_ok.execution_plan.funds["B"].gross_sell > 300.0
    assert direct_ok.execution_plan.funds["X"].gross_buy == pytest.approx(0.0)

    # However, if partial X is actively held (not exited), substitute covariance remains disabled.
    held_x = client.post(
        "/api/current_recommendation",
        json={
            "fund_codes": ["A", "S", "X", "B"],
            "weights": {"A": 0.5, "S": 0.0, "X": 0.0, "B": 0.5},
            "substitute_for": {"S": "A", "X": "A"},
            "current_holdings": {"A": 0.0, "S": 0.0, "X": 200.0, "B": 1000.0},
            "current_cash": 0.0,
            "monthly_budget": 100.0,
            "fund_investment_limits": {"A": {"monthly_limit": 0.0}},
            "rebalance_enabled": True,
            "rebalance_band": 0.02,
        },
    )
    assert held_x.status_code == 200
    advice_held = {item["code"]: item for item in held_x.json()["fund_advice"]}
    assert advice_held["S"]["amount"] == pytest.approx(0.0)
    assert advice_held["B"]["amount"] == pytest.approx(0.0)


def test_backtest_strategies_allows_pre_window_dividend_missing_record_date_but_blocks_straddling(
    monkeypatch,
):
    """Round-3 P2: /api/backtest_strategies allows 2020 completed dividend missing record_date for 2025-01..04, but rejects straddling dividend."""
    dates = pd.bdate_range("2020-01-02", "2025-04-30")
    unit_nav = pd.Series(1.0, index=dates, dtype=float)
    unit_nav.loc[pd.Timestamp("2020-01-05") :] = 0.95
    cum_nav = pd.Series(1.0, index=dates, dtype=float)

    base_divs = [
        {
            "权益登记日": "",
            "除息日": "2020-01-05",
            "每份分红": "每份派现金0.0500元",
            "分红发放日": "2020-01-07",
        }
    ]
    current_divs = list(base_divs)

    def fake_fund_info(symbol, indicator):
        if indicator == "单位净值走势":
            return pd.DataFrame(
                {
                    "净值日期": dates,
                    "单位净值": unit_nav.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "累计净值走势":
            return pd.DataFrame(
                {
                    "净值日期": dates,
                    "累计净值": cum_nav.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "分红送配详情":
            return pd.DataFrame(current_divs)
        return pd.DataFrame()

    fund_list = pd.DataFrame(
        {"基金代码": ["000020"], "基金简称": ["Bond 20"], "基金类型": ["债券型"]}
    ).set_index("基金代码")
    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)

    payload = {
        "fund_codes": ["000020"],
        "weights": {"000020": 1.0},
        "fund_fees": {},
        "start_date": "2025-01-01",
        "end_date": "2025-04-30",
        "monthly_investment": 100.0,
        "include_walk_forward": False,
    }
    ok_resp = client.post("/api/backtest_strategies", json=payload)
    assert ok_resp.status_code == 200
    assert len(ok_resp.json()["fixed_target"]["execution"]) == 4

    # Add a straddling dividend (ex_date=2024-12-31, payment_date=2025-01-03, missing record_date)
    unit_nav.loc[pd.Timestamp("2024-12-31") :] = 0.90
    current_divs = [
        *base_divs,
        {
            "权益登记日": "",
            "除息日": "2024-12-31",
            "每份分红": "每份派现金0.0500元",
            "分红发放日": "2025-01-03",
        },
    ]
    bad_resp = client.post("/api/backtest_strategies", json=payload)
    assert bad_resp.status_code == 400
    assert "total-return data quality" in bad_resp.json()["detail"]


# ---------------------------------------------------------------------------
# Batch 2 round-4 review regressions (1 P1 + 2 P2)
# ---------------------------------------------------------------------------


def test_short_history_exited_fund_does_not_truncate_active_funds_in_current_recommendation(
    monkeypatch,
):
    """Round-4 P1: Exited 0-holding/0-weight X with 42-day history must not truncate 780-day active A/B/S."""
    dates_full = pd.bdate_range(end="2026-10-30", periods=780)
    rng = np.random.default_rng(101)
    r_a = rng.normal(0.0005, 0.012, size=len(dates_full) - 1)
    r_s = 0.98 * r_a + rng.normal(0.0, 0.001, size=len(dates_full) - 1)
    r_b = rng.normal(0.0003, 0.011, size=len(dates_full) - 1)
    r_x = 0.90 * r_a + rng.normal(0.0, 0.003, size=len(dates_full) - 1)

    series_map = {
        "A": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_a)]), index=dates_full
        ),
        "S": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_s)]), index=dates_full
        ),
        "B": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_b)]), index=dates_full
        ),
        "X": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_x)]), index=dates_full
        ),
    }

    fund_list = pd.DataFrame(
        {
            "基金代码": ["A", "S", "B", "X"],
            "基金简称": ["Fund A", "Fund S", "Fund B", "Fund X"],
            "基金类型": ["股票型", "股票型", "债券型", "股票型"],
        }
    ).set_index("基金代码")

    x_length = 780

    def fake_fund_info(symbol, indicator):
        s = series_map[symbol]
        if symbol == "X" and x_length < len(s):
            s = s.iloc[-x_length:]
        if indicator == "单位净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "单位净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "累计净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "累计净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        return pd.DataFrame()

    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)

    payload = {
        "fund_codes": ["A", "S", "X", "B"],
        "weights": {"A": 0.5, "S": 0.0, "X": 0.0, "B": 0.5},
        "substitute_for": {"S": "A", "X": "A"},
        "current_holdings": {"A": 0.0, "S": 0.0, "X": 0.0, "B": 1000.0},
        "current_cash": 0.0,
        "monthly_budget": 100.0,
        "fund_investment_limits": {"A": {"monthly_limit": 0.0}},
        "exit_fund_codes": ["X"],
        "rebalance_enabled": True,
        "rebalance_band": 0.02,
    }

    # Baseline with full 780-day X
    full_resp = client.post("/api/current_recommendation", json=payload)
    assert full_resp.status_code == 200
    full_body = full_resp.json()
    full_advice = {item["code"]: item for item in full_body["fund_advice"]}
    assert full_advice["S"]["action"] == "Buy"
    assert full_advice["S"]["amount"] == pytest.approx(100.0)
    assert full_advice["B"]["action"] == "Sell"
    assert full_advice["B"]["amount"] > 250.0

    # Shorten exited X to 42 trading days -> A/B/S active history must remain intact
    x_length = 42
    short_resp = client.post("/api/current_recommendation", json=payload)
    assert short_resp.status_code == 200
    short_body = short_resp.json()
    short_advice = {item["code"]: item for item in short_body["fund_advice"]}
    assert short_advice["S"]["action"] == "Buy"
    assert short_advice["S"]["amount"] == pytest.approx(100.0)
    assert short_advice["B"]["action"] == "Sell"
    assert short_advice["B"]["amount"] == pytest.approx(
        full_advice["B"]["amount"], abs=1e-2
    )
    assert short_body["rebalancing"]["conditional_buys_after_settlement"]["S"] > 250.0
    assert short_advice["X"]["action"] == "Hold"
    assert short_advice["X"]["amount"] == pytest.approx(0.0)


def test_exiting_all_risky_funds_marks_walk_forward_not_applicable_and_keeps_fixed_target(
    monkeypatch,
):
    """Round-4 P2: Exiting all strategic risky funds returns walk_forward status='not_applicable' instead of 400."""
    dates = pd.date_range("2023-01-31", periods=36, freq="ME")
    nav = pd.DataFrame(
        {
            "A": np.linspace(1.0, 1.2, len(dates)),
            "RiskFree": (1.02 ** ((dates - dates[0]).days / 365.25)),
        },
        index=dates,
    )
    quality = {
        "A": ReturnQuality(status="verified", corporate_action_coverage_complete=True),
        "RiskFree": ReturnQuality(
            status="verified", corporate_action_coverage_complete=True
        ),
    }
    nav.attrs["return_quality"] = quality
    nav.attrs["monthly_total_return"] = nav.copy()
    nav.attrs["daily_nav"] = nav.copy()
    nav.attrs["daily_total_return"] = nav.copy()

    monkeypatch.setattr(
        "api.routes.get_fund_data",
        lambda *a, **k: (nav.copy(), {"A": "Fund A", "RiskFree": "无风险资产"}, []),
    )

    resp = client.post(
        "/api/backtest_strategies",
        json={
            "fund_codes": ["A"],
            "weights": {"A": 0.0, "RiskFree": 1.0},
            "fund_fees": {},
            "start_date": "2023-01-31",
            "end_date": "2025-12-31",
            "initial_holdings": {"A": 500.0},
            "exit_fund_codes": ["A"],
            "risk_free_rate": 0.02,
            "monthly_investment": 100.0,
            "include_walk_forward": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["fixed_target"]["execution"]) == 36
    assert body["walk_forward"]["status"] == "not_applicable"
    assert body["walk_forward"]["strategies"] == {}


def test_backtest_strategies_and_ledger_skip_post_window_dividend_missing_payment_date_but_block_straddling_end(
    monkeypatch,
):
    """Round-4 P2: Post-window dividend (May) missing payment_date does not block Jan-Apr backtest, while straddling-end fails."""
    dates = pd.bdate_range("2025-01-02", "2025-05-15")
    unit_nav = pd.Series(1.0, index=dates, dtype=float)
    unit_nav.loc[pd.Timestamp("2025-05-08") :] = 0.95
    cum_nav = pd.Series(1.0, index=dates, dtype=float)

    current_divs = [
        {
            "权益登记日": "2025-05-07",
            "除息日": "2025-05-08",
            "每份分红": "每份派现金0.0500元",
            "分红发放日": "",
        }
    ]

    def fake_fund_info(symbol, indicator):
        if indicator == "单位净值走势":
            return pd.DataFrame(
                {
                    "净值日期": dates,
                    "单位净值": unit_nav.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "累计净值走势":
            return pd.DataFrame(
                {
                    "净值日期": dates,
                    "累计净值": cum_nav.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "分红送配详情":
            return pd.DataFrame(current_divs)
        return pd.DataFrame()

    fund_list = pd.DataFrame(
        {"基金代码": ["000021"], "基金简称": ["Bond 21"], "基金类型": ["债券型"]}
    ).set_index("基金代码")
    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)

    payload = {
        "fund_codes": ["000021"],
        "weights": {"000021": 1.0},
        "fund_fees": {},
        "start_date": "2025-01-01",
        "end_date": "2025-04-30",
        "monthly_investment": 100.0,
        "include_walk_forward": False,
    }
    ok_resp = client.post("/api/backtest_strategies", json=payload)
    assert ok_resp.status_code == 200
    assert len(ok_resp.json()["fixed_target"]["execution"]) == 4

    # Direct ledger check for post-window event
    ledger = AccountUnitLedger.initialize({"000021": 100.0}, 0.0, {"000021": 1.0})
    post_action = CorporateAction(
        asset_code="000021",
        kind="cash_distribution",
        record_date="2025-05-07",
        ex_date="2025-05-08",
        payment_date=None,
        cash_per_share=0.05,
    )
    prices = pd.DataFrame(
        {"000021": [1.0, 1.0]},
        index=pd.to_datetime(["2025-01-31", "2025-04-30"]),
    )
    ledger.process_actions(
        [post_action],
        pd.Timestamp("2025-01-01"),
        pd.Timestamp("2025-04-30"),
        prices,
        policy="cash",
    )
    assert ledger.cash == pytest.approx(0.0)

    # Straddling-end dividend (record=2025-04-29 <= 2025-04-30, ex=2025-05-02 > 2025-04-30, payment_date=None)
    unit_nav[:] = 1.0
    unit_nav.loc[pd.Timestamp("2025-05-02") :] = 0.95
    current_divs = [
        {
            "权益登记日": "2025-04-29",
            "除息日": "2025-05-02",
            "每份分红": "每份派现金0.0500元",
            "分红发放日": "",
        }
    ]
    bad_resp = client.post("/api/backtest_strategies", json=payload)
    assert bad_resp.status_code == 400
    assert "total-return data quality" in bad_resp.json()["detail"]

    straddling_action = CorporateAction(
        asset_code="000021",
        kind="cash_distribution",
        record_date="2025-04-29",
        ex_date="2025-05-02",
        payment_date=None,
        cash_per_share=0.05,
    )
    with pytest.raises(ValueError, match="record/ex/payment dates are required"):
        ledger.process_actions(
            [straddling_action],
            pd.Timestamp("2025-01-01"),
            pd.Timestamp("2025-04-30"),
            prices,
            policy="cash",
        )


# ---------------------------------------------------------------------------
# Batch 2 round-5 review regression (1 P1)
# ---------------------------------------------------------------------------


def test_short_history_exited_fund_does_not_truncate_backtest_or_walk_forward(
    monkeypatch,
):
    """Round-5 P1: Exited 0-holding/0-weight X with 42-day history must match 780-day X in /api/backtest_strategies."""
    dates_full = pd.bdate_range(end="2026-10-30", periods=780)
    rng = np.random.default_rng(202)
    r_a = rng.normal(0.0004, 0.011, size=len(dates_full) - 1)
    r_s = 0.98 * r_a + rng.normal(0.0, 0.001, size=len(dates_full) - 1)
    r_b = rng.normal(0.0003, 0.010, size=len(dates_full) - 1)
    r_x = 0.91 * r_a + rng.normal(0.0, 0.003, size=len(dates_full) - 1)

    series_map = {
        "A": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_a)]), index=dates_full
        ),
        "S": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_s)]), index=dates_full
        ),
        "B": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_b)]), index=dates_full
        ),
        "X": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_x)]), index=dates_full
        ),
    }

    fund_list = pd.DataFrame(
        {
            "基金代码": ["A", "S", "B", "X"],
            "基金简称": ["Fund A", "Fund S", "Fund B", "Fund X"],
            "基金类型": ["股票型", "股票型", "债券型", "股票型"],
        }
    ).set_index("基金代码")

    x_length = 780

    def fake_fund_info(symbol, indicator):
        s = series_map[symbol]
        if symbol == "X" and x_length < len(s):
            s = s.iloc[-x_length:]
        if indicator == "单位净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "单位净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "累计净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "累计净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        return pd.DataFrame()

    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)

    payload = {
        "fund_codes": ["A", "S", "X", "B"],
        "weights": {"A": 0.5, "S": 0.0, "X": 0.0, "B": 0.5},
        "fund_fees": {},
        "start_date": dates_full[0].strftime("%Y-%m-%d"),
        "end_date": dates_full[-1].strftime("%Y-%m-%d"),
        "substitute_for": {"S": "A", "X": "A"},
        "initial_holdings": {},
        "fund_investment_limits": {"A": {"monthly_limit": 0.0}},
        "exit_fund_codes": ["X"],
        "monthly_investment": 100.0,
        "rebalance_enabled": True,
        "include_walk_forward": True,
    }

    full_resp = client.post("/api/backtest_strategies", json=payload)
    assert full_resp.status_code == 200
    full_body = full_resp.json()

    x_length = 42
    short_resp = client.post("/api/backtest_strategies", json=payload)
    assert short_resp.status_code == 200
    short_body = short_resp.json()

    full_exec = full_body["fixed_target"]["execution"]
    short_exec = short_body["fixed_target"]["execution"]
    assert len(full_exec) >= 35
    assert list(short_exec.keys()) == list(full_exec.keys())
    assert short_body["fixed_target"]["total_invested"] == pytest.approx(
        full_body["fixed_target"]["total_invested"]
    )
    assert short_body["fixed_target"]["final_value"] == pytest.approx(
        full_body["fixed_target"]["final_value"], rel=1e-6, abs=1e-4
    )
    for month_key in full_exec:
        assert short_exec[month_key]["total_gross_buy"] == pytest.approx(
            full_exec[month_key]["total_gross_buy"], abs=1e-4
        )
        assert short_exec[month_key]["funds"]["S"]["gross_buy"] == pytest.approx(
            full_exec[month_key]["funds"]["S"]["gross_buy"], abs=1e-4
        )
        assert short_exec[month_key]["funds"]["X"]["gross_buy"] == pytest.approx(0.0)
        assert short_exec[month_key]["funds"]["X"]["gross_sell"] == pytest.approx(0.0)

    assert len(short_body["dca"]["execution"]) == len(full_body["dca"]["execution"])
    assert short_body["dca"]["final_value"] == pytest.approx(
        full_body["dca"]["final_value"], rel=1e-6, abs=1e-4
    )
    assert len(short_body["lump_sum"]["execution"]) == len(
        full_body["lump_sum"]["execution"]
    )

    full_wf = full_body["walk_forward"]
    short_wf = short_body["walk_forward"]
    assert full_wf["status"] == "ok"
    assert short_wf["status"] == "ok"
    assert short_wf["evaluation_months"] == full_wf["evaluation_months"]
    for strat in ("equal_weight_dca", "fixed_weight_dca", "full_strategy"):
        assert short_wf["strategies"][strat]["final_wealth"] == pytest.approx(
            full_wf["strategies"][strat]["final_wealth"], rel=1e-6, abs=1e-4
        )
        assert short_wf["strategies"][strat][
            "total_substitute_purchases"
        ] == pytest.approx(
            full_wf["strategies"][strat]["total_substitute_purchases"], abs=1e-4
        )
        assert all(
            entry["actual_basket_weights"]["X"] == pytest.approx(0.0)
            for entry in short_wf["strategies"][strat]["data_access_audit"]
        )


# ---------------------------------------------------------------------------
# Batch 2 round-6 review regressions (1 P1 + 1 P2)
# ---------------------------------------------------------------------------


def test_100pct_risk_free_backtest_with_only_exited_short_history_x_uses_requested_dates(
    monkeypatch,
):
    """Round-6 P1: 100% RiskFree target with only exited 0-holding X (42 days vs 780 days) must keep full 35 periods."""
    dates_full = pd.bdate_range(end="2026-10-30", periods=780)
    rng = np.random.default_rng(303)
    r_x = rng.normal(0.0003, 0.010, size=len(dates_full) - 1)
    s_x = pd.Series(np.concatenate([[1.0], np.cumprod(1.0 + r_x)]), index=dates_full)
    fund_list = pd.DataFrame(
        {"基金代码": ["X"], "基金简称": ["Fund X"], "基金类型": ["股票型"]}
    ).set_index("基金代码")

    x_length = 780

    def fake_fund_info(symbol, indicator):
        s = s_x.iloc[-x_length:] if x_length < len(s_x) else s_x
        if indicator == "单位净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "单位净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "累计净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "累计净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        return pd.DataFrame()

    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)

    payload = {
        "fund_codes": ["X"],
        "weights": {"X": 0.0, "RiskFree": 1.0},
        "fund_fees": {},
        "start_date": dates_full[0].strftime("%Y-%m-%d"),
        "end_date": dates_full[-1].strftime("%Y-%m-%d"),
        "initial_holdings": {},
        "exit_fund_codes": ["X"],
        "risk_free_rate": 0.02,
        "monthly_investment": 100.0,
        "include_walk_forward": True,
    }

    full_resp = client.post("/api/backtest_strategies", json=payload)
    assert full_resp.status_code == 200
    full_body = full_resp.json()

    x_length = 42
    short_resp = client.post("/api/backtest_strategies", json=payload)
    assert short_resp.status_code == 200
    short_body = short_resp.json()

    assert len(full_body["fixed_target"]["execution"]) == 35
    assert len(short_body["fixed_target"]["execution"]) == 35
    assert full_body["fixed_target"]["total_invested"] == pytest.approx(3500.0)
    assert short_body["fixed_target"]["total_invested"] == pytest.approx(3500.0)
    assert short_body["fixed_target"]["final_value"] == pytest.approx(
        full_body["fixed_target"]["final_value"], rel=1e-6, abs=1e-4
    )
    for period in short_body["fixed_target"]["execution"].values():
        assert period["funds"]["X"]["gross_buy"] == pytest.approx(0.0)
        assert period["funds"]["X"]["gross_sell"] == pytest.approx(0.0)
    assert full_body["walk_forward"]["status"] == "not_applicable"
    assert short_body["walk_forward"]["status"] == "not_applicable"


def test_partial_quality_on_exited_zero_holding_fund_warns_without_blocking_backtest(
    monkeypatch,
):
    """Round-6 P2: Partial quality on exited 0-holding 42-day X emits warning without blocking active backtest; held/non-exited X still blocks."""
    dates_full = pd.bdate_range(end="2026-10-30", periods=780)
    rng = np.random.default_rng(404)
    r_a = rng.normal(0.0004, 0.011, size=len(dates_full) - 1)
    r_s = 0.98 * r_a + rng.normal(0.0, 0.001, size=len(dates_full) - 1)
    r_b = rng.normal(0.0003, 0.010, size=len(dates_full) - 1)
    r_x = 0.91 * r_a + rng.normal(0.0, 0.003, size=len(dates_full) - 1)

    series_map = {
        "A": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_a)]), index=dates_full
        ),
        "S": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_s)]), index=dates_full
        ),
        "B": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_b)]), index=dates_full
        ),
        "X": pd.Series(
            np.concatenate([[1.0], np.cumprod(1.0 + r_x)]), index=dates_full
        ),
    }

    fund_list = pd.DataFrame(
        {
            "基金代码": ["A", "S", "B", "X"],
            "基金简称": ["Fund A", "Fund S", "Fund B", "Fund X"],
            "基金类型": ["股票型", "股票型", "债券型", "股票型"],
        }
    ).set_index("基金代码")

    def fake_fund_info(symbol, indicator):
        s = series_map[symbol].iloc[-42:] if symbol == "X" else series_map[symbol]
        if indicator == "单位净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "单位净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "累计净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "累计净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "分红送配详情" and symbol == "X":
            # In-window dividend missing record_date makes X partial with incomplete coverage.
            return pd.DataFrame(
                [
                    {
                        "权益登记日": "",
                        "除息日": s.index[-10].strftime("%Y-%m-%d"),
                        "每份分红": "每份派现金0.0100元",
                        "分红发放日": s.index[-8].strftime("%Y-%m-%d"),
                    }
                ]
            )
        return pd.DataFrame()

    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)

    base_payload = {
        "fund_codes": ["A", "S", "X", "B"],
        "weights": {"A": 0.5, "S": 0.0, "X": 0.0, "B": 0.5},
        "fund_fees": {},
        "start_date": dates_full[0].strftime("%Y-%m-%d"),
        "end_date": dates_full[-1].strftime("%Y-%m-%d"),
        "substitute_for": {"S": "A", "X": "A"},
        "initial_holdings": {},
        "fund_investment_limits": {"A": {"monthly_limit": 0.0}},
        "exit_fund_codes": ["X"],
        "monthly_investment": 100.0,
        "rebalance_enabled": True,
        "include_walk_forward": True,
    }

    ok_resp = client.post("/api/backtest_strategies", json=base_payload)
    assert ok_resp.status_code == 200
    ok_body = ok_resp.json()
    assert len(ok_body["fixed_target"]["execution"]) >= 35
    assert ok_body["walk_forward"]["status"] == "ok"
    assert any("X" in w for w in ok_body["warnings"])

    # If X is held (initial_holdings > 0), partial quality on X must still block with HTTP 400.
    held_resp = client.post(
        "/api/backtest_strategies",
        json={**base_payload, "initial_holdings": {"X": 200.0}},
    )
    assert held_resp.status_code == 400
    assert "X" in held_resp.json()["detail"]

    # If X is NOT exited (could still be traded as a substitute), partial quality must still block with HTTP 400.
    non_exited_resp = client.post(
        "/api/backtest_strategies",
        json={**base_payload, "exit_fund_codes": []},
    )
    assert non_exited_resp.status_code == 400
    assert "X" in non_exited_resp.json()["detail"]


def test_100pct_risk_free_valuation_unaffected_by_exited_money_fund_weekend_dates(
    monkeypatch,
):
    """Round-7 P2: Weekend records on exited 0-holding money-fund X must not alter synthetic RiskFree valuation."""
    cal_dates = pd.date_range(end="2026-10-31", periods=780, freq="D")
    s_x = pd.Series(
        (1.015 ** ((cal_dates - cal_dates[0]).days / 365.25)), index=cal_dates
    )
    fund_list = pd.DataFrame(
        {"基金代码": ["X"], "基金简称": ["Money X"], "基金类型": ["货币型"]}
    ).set_index("基金代码")

    x_length = 780

    def fake_money_history(symbol):
        s = s_x.iloc[-x_length:] if x_length < len(s_x) else s_x
        return pd.DataFrame(
            {
                "净值日期": s.index.strftime("%Y-%m-%d"),
                "每万份收益": [0.5] * len(s),
                "7日年化收益率": [1.8] * len(s),
                "申购状态": ["开放申购"] * len(s),
                "赎回状态": ["开放赎回"] * len(s),
            }
        )

    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data._fetch_money_fund_history", fake_money_history)
    monkeypatch.setattr("core.data.MONEY_FUND_NAV_CACHE", {})

    payload = {
        "fund_codes": ["X"],
        "weights": {"X": 0.0, "RiskFree": 1.0},
        "fund_fees": {},
        "start_date": "2023-11-01",
        "end_date": "2026-10-30",
        "initial_holdings": {},
        "exit_fund_codes": ["X"],
        "risk_free_rate": 0.02,
        "monthly_investment": 100.0,
        "include_walk_forward": True,
    }

    full_resp = client.post("/api/backtest_strategies", json=payload)
    assert full_resp.status_code == 200
    full_body = full_resp.json()

    monkeypatch.setattr("core.data.MONEY_FUND_NAV_CACHE", {})
    x_length = 42
    short_resp = client.post("/api/backtest_strategies", json=payload)
    assert short_resp.status_code == 200
    short_body = short_resp.json()

    assert len(full_body["fixed_target"]["execution"]) == 35
    assert len(short_body["fixed_target"]["execution"]) == 35
    assert full_body["fixed_target"]["total_invested"] == pytest.approx(3500.0)
    assert short_body["fixed_target"]["total_invested"] == pytest.approx(3500.0)
    # Exact valuation parity (previously diverged by ~0.0552 due to weekend RiskFree sampling).
    assert short_body["fixed_target"]["final_value"] == pytest.approx(
        full_body["fixed_target"]["final_value"], rel=0, abs=1e-9
    )
    assert (
        short_body["fixed_target"]["unit_nav_history"]
        == full_body["fixed_target"]["unit_nav_history"]
    )
    assert short_body["walk_forward"]["status"] == "not_applicable"


# ---------------------------------------------------------------------------
# Post-Batch-2 account risk display regressions (2 P2)
# ---------------------------------------------------------------------------


def test_exited_money_fund_weekend_dates_do_not_distort_mixed_account_risk(
    monkeypatch,
):
    """P2: Weekend rows on exited 0-holding money-fund X must not inject zero-return days into A + RiskFree account risk."""
    bdays = pd.bdate_range(end="2026-10-30", periods=520)
    rng = np.random.default_rng(505)
    r_a = rng.normal(0.0004, 0.010, size=len(bdays) - 1)
    s_a = pd.Series(np.concatenate([[1.0], np.cumprod(1.0 + r_a)]), index=bdays)

    cal_dates = pd.date_range(end="2026-10-31", periods=780, freq="D")
    fund_list = pd.DataFrame(
        {
            "基金代码": ["A", "X"],
            "基金简称": ["Fund A", "Money X"],
            "基金类型": ["股票型", "货币型"],
        }
    ).set_index("基金代码")

    x_length = 780

    def fake_fund_info(symbol, indicator):
        if symbol == "A":
            if indicator == "单位净值走势":
                return pd.DataFrame(
                    {
                        "净值日期": s_a.index,
                        "单位净值": s_a.map(lambda v: f"{v:.4f}").values,
                    }
                )
            if indicator == "累计净值走势":
                return pd.DataFrame(
                    {
                        "净值日期": s_a.index,
                        "累计净值": s_a.map(lambda v: f"{v:.4f}").values,
                    }
                )
        return pd.DataFrame()

    def fake_money_history(symbol):
        dates = cal_dates[-x_length:] if x_length < len(cal_dates) else cal_dates
        return pd.DataFrame(
            {
                "净值日期": dates.strftime("%Y-%m-%d"),
                "每万份收益": [0.5] * len(dates),
                "7日年化收益率": [1.8] * len(dates),
                "申购状态": ["开放申购"] * len(dates),
                "赎回状态": ["开放赎回"] * len(dates),
            }
        )

    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)
    monkeypatch.setattr("core.data._fetch_money_fund_history", fake_money_history)
    monkeypatch.setattr("core.data.MONEY_FUND_NAV_CACHE", {})

    base_payload = {
        "fund_codes": ["A"],
        "weights": {"A": 0.5, "RiskFree": 0.5},
        "current_holdings": {"A": 500.0, "RiskFree": 500.0},
        "current_cash": 0.0,
        "monthly_budget": 0.0,
        "risk_free_rate": 0.02,
    }
    baseline_resp = client.post("/api/current_recommendation", json=base_payload)
    assert baseline_resp.status_code == 200
    baseline_risk = baseline_resp.json()["projected_account_risk"]
    assert baseline_risk["status"] != "unavailable"
    assert baseline_risk["annualized_volatility"] is not None

    with_x_payload = {
        "fund_codes": ["A", "X"],
        "weights": {"A": 0.5, "X": 0.0, "RiskFree": 0.5},
        "current_holdings": {"A": 500.0, "X": 0.0, "RiskFree": 500.0},
        "current_cash": 0.0,
        "monthly_budget": 0.0,
        "risk_free_rate": 0.02,
        "exit_fund_codes": ["X"],
    }
    monkeypatch.setattr("core.data.MONEY_FUND_NAV_CACHE", {})
    x_length = 780
    full_x_resp = client.post("/api/current_recommendation", json=with_x_payload)
    assert full_x_resp.status_code == 200
    full_x_risk = full_x_resp.json()["projected_account_risk"]

    monkeypatch.setattr("core.data.MONEY_FUND_NAV_CACHE", {})
    x_length = 42
    short_x_resp = client.post("/api/current_recommendation", json=with_x_payload)
    assert short_x_resp.status_code == 200
    short_x_risk = short_x_resp.json()["projected_account_risk"]

    for risk_out in (full_x_risk, short_x_risk):
        assert risk_out["status"] == baseline_risk["status"]
        assert risk_out["observations"] == baseline_risk["observations"]
        assert risk_out["annualized_volatility"] == pytest.approx(
            baseline_risk["annualized_volatility"], rel=0, abs=1e-12
        )
        assert risk_out["cvar_loss"] == pytest.approx(
            baseline_risk["cvar_loss"], rel=0, abs=1e-12
        )
        assert risk_out["max_drawdown"] == pytest.approx(
            baseline_risk["max_drawdown"], rel=0, abs=1e-12
        )


def test_zero_exposure_partial_exited_fund_does_not_disable_held_account_risk(
    monkeypatch,
):
    """P2: Partial return quality on exited zero-exposure X must keep A + RiskFree account risk available while warning on X."""
    bdays = pd.bdate_range(end="2026-10-30", periods=520)
    rng = np.random.default_rng(606)
    r_a = rng.normal(0.0004, 0.010, size=len(bdays) - 1)
    s_a = pd.Series(np.concatenate([[1.0], np.cumprod(1.0 + r_a)]), index=bdays)
    s_x = pd.Series(np.linspace(1.0, 1.02, 42), index=bdays[-42:])

    fund_list = pd.DataFrame(
        {
            "基金代码": ["A", "X"],
            "基金简称": ["Fund A", "Fund X"],
            "基金类型": ["股票型", "股票型"],
        }
    ).set_index("基金代码")

    x_partial = False

    def fake_fund_info(symbol, indicator):
        s = s_a if symbol == "A" else s_x
        if indicator == "单位净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "单位净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "累计净值走势":
            return pd.DataFrame(
                {
                    "净值日期": s.index,
                    "累计净值": s.map(lambda v: f"{v:.4f}").values,
                }
            )
        if indicator == "分红送配详情" and symbol == "X" and x_partial:
            return pd.DataFrame(
                [
                    {
                        "权益登记日": "",
                        "除息日": s.index[-10].strftime("%Y-%m-%d"),
                        "每份分红": "每份派现金0.0100元",
                        "分红发放日": s.index[-8].strftime("%Y-%m-%d"),
                    }
                ]
            )
        return pd.DataFrame()

    monkeypatch.setattr("core.data._get_fund_list", lambda: fund_list)
    monkeypatch.setattr("core.data.ak.fund_open_fund_info_em", fake_fund_info)

    payload = {
        "fund_codes": ["A", "X"],
        "weights": {"A": 0.5, "X": 0.0, "RiskFree": 0.5},
        "current_holdings": {"A": 500.0, "X": 0.0, "RiskFree": 500.0},
        "current_cash": 0.0,
        "monthly_budget": 0.0,
        "risk_free_rate": 0.02,
        "exit_fund_codes": ["X"],
    }

    verified_resp = client.post("/api/current_recommendation", json=payload)
    assert verified_resp.status_code == 200
    verified_risk = verified_resp.json()["projected_account_risk"]
    assert verified_risk["status"] != "unavailable"

    x_partial = True
    partial_resp = client.post("/api/current_recommendation", json=payload)
    assert partial_resp.status_code == 200
    partial_body = partial_resp.json()
    partial_risk = partial_body["projected_account_risk"]
    assert partial_risk["status"] == verified_risk["status"]
    assert partial_risk["annualized_volatility"] == pytest.approx(
        verified_risk["annualized_volatility"], rel=0, abs=1e-12
    )
    assert partial_risk["cvar_loss"] == pytest.approx(
        verified_risk["cvar_loss"], rel=0, abs=1e-12
    )
    assert any("X" in w for w in partial_body["warnings"])

    # If partial X is actually held after trade (positive exposure), account risk MUST remain unavailable.
    held_x_resp = client.post(
        "/api/current_recommendation",
        json={
            **payload,
            "current_holdings": {"A": 500.0, "X": 200.0, "RiskFree": 500.0},
            "exit_fund_codes": [],
            "rebalance_enabled": False,
        },
    )
    assert held_x_resp.status_code == 200
    assert held_x_resp.json()["projected_account_risk"]["status"] == "unavailable"
