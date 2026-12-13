"""Regression tests for bugs identified and fixed during the proactive bug audit."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from agent.bridge import LocalAgentRuntime
from agent.model_adapters import StepOutcome, ToolAction
from agent.turn import ManagedSession
from agent.workbench_context import WorkbenchContext
from api import agent_routes, routes
from core import data as core_data
from core.backtest import backtest_fixed_target, simulate_strategy_frontier
from core.history_proxy import apply_history_proxies_to_loaded_data
from core.risk import calculate_asset_diagnostics
from core.walk_forward import evaluate_executable_walk_forward
from main import app


def test_open_fund_nav_drops_nat_and_deduplicates_identical_dates(monkeypatch):
    unit_frame = pd.DataFrame(
        {
            "净值日期": ["2025-01-02", "2025-01-02", "2025-01-03", ""],
            "单位净值": ["1.0000", "1.0000", "1.0200", "1.0500"],
        }
    )
    cum_frame = pd.DataFrame(
        {
            "净值日期": ["2025-01-02", "2025-01-02", "2025-01-03", "invalid-date"],
            "累计净值": ["1.0000", "1.0000", "1.0200", "1.0500"],
        }
    )
    empty_actions = pd.DataFrame()

    def fake_em(symbol: str, indicator: str):
        if indicator == "单位净值走势":
            return unit_frame.copy()
        if indicator == "累计净值走势":
            return cum_frame.copy()
        return empty_actions.copy()

    monkeypatch.setattr(core_data.ak, "fund_open_fund_info_em", fake_em)
    monkeypatch.setattr(core_data, "OPEN_FUND_NAV_CACHE", {})

    nav = core_data._get_fund_nav("000001", "混合型")
    assert not nav.index.isna().any()
    assert not nav.index.has_duplicates
    assert list(nav.index.strftime("%Y-%m-%d")) == ["2025-01-02", "2025-01-03"]
    assert nav.attrs["return_quality"].status == "reconciled"


def test_open_fund_nav_rejects_conflicting_same_day_values(monkeypatch):
    conflict_frame = pd.DataFrame(
        {
            "净值日期": ["2025-01-02", "2025-01-02", "2025-01-03"],
            "单位净值": ["1.0000", "1.0500", "1.0200"],
        }
    )

    monkeypatch.setattr(
        core_data.ak,
        "fund_open_fund_info_em",
        lambda symbol, indicator: conflict_frame.copy(),
    )
    monkeypatch.setattr(core_data, "OPEN_FUND_NAV_CACHE", {})

    with pytest.raises(ValueError, match="同日冲突"):
        core_data._get_fund_nav("000001", "混合型")


def test_open_fund_nav_records_warning_on_conflicting_cumulative_nav(monkeypatch):
    unit_frame = pd.DataFrame(
        {
            "净值日期": ["2025-01-02", "2025-01-03"],
            "单位净值": ["1.0000", "1.0200"],
        }
    )
    cum_conflict_frame = pd.DataFrame(
        {
            "净值日期": ["2025-01-02", "2025-01-02", "2025-01-03"],
            "累计净值": ["1.0000", "1.0500", "1.0200"],
        }
    )
    empty_actions = pd.DataFrame()

    def fake_em(symbol: str, indicator: str):
        if indicator == "单位净值走势":
            return unit_frame.copy()
        if indicator == "累计净值走势":
            return cum_conflict_frame.copy()
        return empty_actions.copy()

    monkeypatch.setattr(core_data.ak, "fund_open_fund_info_em", fake_em)
    monkeypatch.setattr(core_data, "OPEN_FUND_NAV_CACHE", {})

    nav = core_data._get_fund_nav("000001", "混合型")
    quality = nav.attrs["return_quality"]
    assert quality.status == "partial"
    assert any(
        "累计净值存在同日冲突记录" in w and "2025-01-02" in w for w in quality.warnings
    )


def test_asset_diagnostics_handles_single_row_nav_with_risk_free():
    single_nav = pd.DataFrame(
        {"000001": [1.0], "RiskFree": [1.0]},
        index=pd.DatetimeIndex(["2025-01-31"]),
    )
    diagnostics = calculate_asset_diagnostics(
        single_nav, {"000001": "Bond", "RiskFree": "RiskFree"}, []
    )
    by_code = {item["code"]: item for item in diagnostics}
    assert by_code["000001"]["sharpe_vs_riskfree"] == 0.0
    assert by_code["000001"]["sharpe_rank"] == 1
    assert by_code["000001"]["status"] == "below_risk_free"
    assert by_code["RiskFree"]["sharpe_vs_riskfree"] is None
    assert by_code["RiskFree"]["status"] == "risk_free_anchor"


def test_fund_list_deduplicates_codes_on_init(monkeypatch):
    dup_list = pd.DataFrame(
        {
            "基金代码": ["000001", "000001", "000002"],
            "基金简称": ["华夏成长", "华夏成长(重复)", "广发稳健"],
            "基金类型": ["混合型", "混合型", "债券型"],
        }
    )
    monkeypatch.setattr(core_data, "FUND_LIST_CACHE", None)
    monkeypatch.setattr(core_data.ak, "fund_name_em", lambda: dup_list.copy())

    names = core_data.get_fund_names(["000001", "000002"])
    assert names == {"000001": "华夏成长", "000002": "广发稳健"}


def test_simulate_strategy_frontier_uses_actual_backtest_window_cagr():
    dates = pd.date_range("2025-01-31", periods=12, freq="ME")
    nav = pd.DataFrame({"000001": [1.0 + 0.02 * i for i in range(12)]}, index=dates)
    weights = {"000001": 1.0}
    bt = backtest_fixed_target(
        nav, weights, 1000.0, initial_holdings={"000001": 10000.0}
    )
    points = simulate_strategy_frontier(
        [{"risk": 0.1, "weights": weights}],
        nav,
        {},
        "2020-01-01",
        "2025-12-31",
        0.02,
        initial_lump_sum=10000.0,
        monthly_investment=1000.0,
    )
    assert points[0]["return"] == pytest.approx(bt["annualized_return"], rel=1e-9)

    # Single-observation span (0 days) should return 0.0 cleanly.
    single_nav = nav.iloc[:1]
    single_points = simulate_strategy_frontier(
        [{"risk": 0.0, "weights": weights}],
        single_nav,
        {},
        "2025-01-31",
        "2025-01-31",
        0.02,
        initial_lump_sum=0.0,
        monthly_investment=1000.0,
    )
    assert single_points[0]["return"] == 0.0


def test_walk_forward_turnover_counts_risk_free_purchases():
    dates = pd.date_range("2022-01-31", periods=30, freq="ME")
    nav = pd.DataFrame(
        {
            "000001": [1.0 + 0.01 * i + (0.05 if i % 2 else -0.02) for i in range(30)],
            "RiskFree": [1.002**i for i in range(30)],
        },
        index=dates,
    )
    wf = evaluate_executable_walk_forward(
        nav, {}, monthly_investment=1000.0, min_train_months=24
    )
    full = wf["strategies"]["full_strategy"]
    assert full["final_wealth"] > 6000.0
    assert full["total_turnover"] > 1.0


def test_asset_diagnostics_two_rows_produces_strict_json_without_nan():
    df = pd.DataFrame(
        {"000001": [1.0, 1.05]},
        index=pd.to_datetime(["2025-01-31", "2025-02-28"]),
    )
    diagnostics = calculate_asset_diagnostics(df, {"000001": "F1"}, [])
    assert diagnostics[0]["annualized_volatility"] == 0.0
    encoded = json.dumps(diagnostics, allow_nan=False)
    assert "000001" in encoded


def test_actual_fills_returns_404_for_unknown_decision_hash(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(tmp_path / "audit.sqlite3"))
    with TestClient(app) as client:
        response = client.post(
            "/api/actual_fills",
            json={
                "decision_hash": "a" * 64,
                "filled_at": "2026-04-01",
                "fills": {"000001": 1000.0},
                "fees": {"000001": 1.5},
            },
        )
    assert response.status_code == 404
    assert "Unknown decision_hash" in response.json()["detail"]


def test_current_recommendation_passes_empty_align_codes_when_all_funds_exit(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(tmp_path / "audit.sqlite3"))
    captured = {}
    dates = pd.date_range("2024-01-31", periods=12, freq="ME")
    fake_df = pd.DataFrame(
        {
            "000001": [1.0] * len(dates),
            "RiskFree": [1.002**i for i in range(len(dates))],
        },
        index=dates,
    )

    def spy_get_fund_data(fund_codes, start_date, end_date, risk_free_rate, **kwargs):
        captured["kwargs"] = kwargs
        return fake_df.copy(), {"000001": "F1", "RiskFree": "无风险资产"}, []

    monkeypatch.setattr(routes, "get_fund_data", spy_get_fund_data)
    with TestClient(app) as client:
        response = client.post(
            "/api/current_recommendation",
            json={
                "fund_codes": ["000001"],
                "weights": {"RiskFree": 1.0},
                "risk_free_rate": 0.02,
                "current_holdings": {"000001": 1000.0},
                "exit_fund_codes": ["000001"],
                "monthly_budget": 1000.0,
            },
        )
    assert response.status_code == 200
    assert captured["kwargs"].get("align_codes") == []


def test_apply_history_proxies_raises_value_error_for_unknown_code():
    idx = pd.to_datetime(["2025-01-02", "2025-01-03"])
    series = pd.Series([1.0, 1.01], index=idx)
    with pytest.raises(ValueError, match="unknown fund code"):
        apply_history_proxies_to_loaded_data(
            {"000001": series},
            {"000001": series},
            {"999999": {"proxy_code": "510300", "source": "auto"}},
            end_date=None,
        )


def test_local_runtime_does_not_emit_duplicate_error_event():
    from agent.bridge import MAX_TOOLS

    async def run():
        class ExceedingAdapter:
            provider = "gemini"

            async def close(self):
                return None

            async def stream_step(self, history, *, instructions, tools, on_text):
                return StepOutcome(
                    tool_calls=[
                        ToolAction(
                            call_id=f"c{i}",
                            name="get_workbench_snapshot",
                            arguments={},
                        )
                        for i in range(MAX_TOOLS + 1)
                    ],
                    assistant_record={
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [],
                    },
                )

        runtime = LocalAgentRuntime(ExceedingAdapter())
        ctx = WorkbenchContext(
            version=1,
            language="zh",
            stage="assets",
            assets=[],
            confirmed_target_weights=None,
            plan={"status": "missing", "decision_hash": None, "meta": None},
            analysis=None,
            budget=None,
            backtest=None,
        )
        session = ManagedSession(provider="gemini")
        turn = runtime.start(session, uuid4(), ctx, "test")
        await turn.task
        error_events = [event for event in turn.events if event[0] == "error"]
        assert len(error_events) == 1
        assert error_events[0][1]["code"] == "TOOL_LIMIT"
        assert turn.status == "failed"

    asyncio.run(run())


def test_local_runtime_allows_multi_step_turns_beyond_legacy_8_tool_cap():
    from agent.bridge import MAX_TOOLS

    assert MAX_TOOLS >= 24

    async def run():
        class MultiStepAdapter:
            provider = "gemini"

            def __init__(self):
                self.step = 0

            async def close(self):
                return None

            async def stream_step(self, history, *, instructions, tools, on_text):
                self.step += 1
                if self.step <= 3:
                    return StepOutcome(
                        tool_calls=[
                            ToolAction(
                                call_id=f"c_{self.step}_{i}",
                                name="get_workbench_snapshot",
                                arguments={"section": "current"},
                            )
                            for i in range(4)
                        ],
                        assistant_record={
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [],
                        },
                    )
                on_text("完成12次工具调用后的总结")
                return StepOutcome(
                    text="完成12次工具调用后的总结",
                    tool_calls=[],
                    assistant_record={
                        "role": "assistant",
                        "content": "完成12次工具调用后的总结",
                        "tool_calls": [],
                    },
                )

        runtime = LocalAgentRuntime(MultiStepAdapter())
        ctx = WorkbenchContext(
            version=1,
            language="zh",
            stage="assets",
            assets=[],
            confirmed_target_weights=None,
            plan={"status": "missing", "decision_hash": None, "meta": None},
            analysis=None,
            budget=None,
            backtest=None,
        )
        session = ManagedSession(provider="gemini")
        turn = runtime.start(session, uuid4(), ctx, "test")
        await turn.task
        assert turn.status == "completed"
        assert len(turn.tool_calls) == 12

    asyncio.run(run())


def test_agent_settings_validation_failure_preserves_existing_bridges(
    monkeypatch, tmp_path
):
    monkeypatch.setenv(
        "QUANT_COMPASS_AGENT_SETTINGS_PATH", str(tmp_path / "agent_settings.json")
    )
    fake_bridge = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(agent_routes.SERVICE, "_owned", [fake_bridge])
    monkeypatch.setattr(agent_routes.SERVICE, "gemini_bridge", fake_bridge)

    with TestClient(app) as client:
        response = client.put(
            "/api/agent/settings",
            json={"providers": {"gemini": {"base_url": "ftp://invalid.example"}}},
        )
        assert response.status_code == 400
        assert fake_bridge.close.await_count == 0
        assert agent_routes.SERVICE.gemini_bridge is fake_bridge


def test_constrained_tracking_qp_converges_accurately_across_wealth_scales():
    from core.execution_optimizer import allocate_buy_amounts

    cov = pd.DataFrame(
        [
            [0.040, 0.039, 0.000],
            [0.039, 0.040, 0.000],
            [0.000, 0.000, 0.040],
        ],
        index=["A", "S", "B"],
        columns=["A", "S", "B"],
    )
    for scale in (1.0, 1000.0):
        result = allocate_buy_amounts(
            fund_codes=["A", "S", "B"],
            post_sell_holdings={"A": 0.0, "S": 0.0, "B": 500.0 * scale},
            target_holdings={"A": 500.0 * scale, "S": 0.0, "B": 500.0 * scale},
            target_weights={"A": 0.5, "S": 0.0, "B": 0.5},
            buy_fees={"A": 0.0, "S": 0.0, "B": 0.0},
            max_cash_to_spend=500.0 * scale,
            investment_limits={"A": {"monthly_limit": 0.0}},
            timestamp="2025-01-01",
            allocation_method="constrained_tracking",
            covariance=cov,
            substitute_for={"S": "A"},
        )
        assert result.diagnostics.status == "ok"
        assert not result.diagnostics.fallback_used
        assert result.gross_allocations["S"] == pytest.approx(
            487.5 * scale, rel=0.0, abs=1e-6 * scale
        )


def test_agent_openapi_pins_rfc9110_error_descriptions():
    from main import app

    paths = app.openapi()["paths"]
    agent_operations = [
        operation
        for path, methods in paths.items()
        if path.startswith("/api/agent/")
        for operation in methods.values()
        if isinstance(operation, dict) and "responses" in operation
    ]
    assert agent_operations
    for operation in agent_operations:
        assert operation["responses"]["413"]["description"] == "Content Too Large"
        assert operation["responses"]["422"]["description"] == "Unprocessable Content"
