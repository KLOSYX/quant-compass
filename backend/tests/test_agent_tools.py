import sqlite3
from unittest.mock import Mock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from agent.simulation import SIMULATION_TOOL, simulate_what_if
from agent.tools import execute_bounded
from tests import agent_fixtures
from tests.agent_fixtures import audit_tables
from api import routes
from core.audit_store import AuditStore
from core.domain import ReturnQuality
from main import app

common_recommendation = agent_fixtures.common_recommendation


def test_common_what_if_matches_actual_entrypoint_and_writes_nothing(
    monkeypatch, common_recommendation
):
    path, request, result, context, get_data = common_recommendation
    ledger_before = audit_tables(path), path.read_bytes()
    context_before = context.model_dump()

    def require_no_side_effect(*args, **kwargs):
        pytest.fail("A scenario may not fetch market data or write the audit ledger")

    open_sqlite = sqlite3.connect

    def read_only_connect(database, **kwargs):
        assert database == f"{path.resolve().as_uri()}?mode=ro"
        assert kwargs["uri"] is True
        return open_sqlite(database, **kwargs)

    with monkeypatch.context() as checked:
        checked.setattr(routes, "get_fund_data", require_no_side_effect)
        checked.setattr(AuditStore, "__init__", require_no_side_effect)
        checked.setattr(sqlite3, "connect", read_only_connect)
        identity = simulate_what_if(context, {"overrides": {"monthly_budget": 3000}})
        trial = execute_bounded(
            SIMULATION_TOOL, context, {"overrides": {"monthly_budget_delta": 2000}}
        )

    assert (audit_tables(path), path.read_bytes()) == ledger_before
    assert context.model_dump() == context_before
    assert get_data.call_count == 1
    assert identity.status == "ok", identity.error
    assert identity.data["baseline"] == identity.data["scenario"]
    assert trial.status == "ok", trial.error
    assert trial.data["projected_account_risk"] is None
    assert trial.data["risk_status"] == "not_recomputed"
    assert trial.data["market_snapshot_hash"] == result["market_snapshot_hash"]
    assert trial.data["base_decision_hash"] == result["decision_hash"]

    with TestClient(app) as client:
        response = client.post(
            "/api/current_recommendation", json={**request, "monthly_budget": 5000}
        )
    assert response.status_code == 200, response.text
    independent = response.json()
    assert independent["market_snapshot_hash"] == result["market_snapshot_hash"]
    for projection, reference, expected_buys in (
        (trial.data["baseline"], result, [1200, 1162.8, 582.9]),
        (trial.data["scenario"], independent, [1200, 1876.8, 984.9]),
    ):
        rows = {row["code"]: row for row in projection["rows"]}
        assert list(rows) == ["Z", "A", "RiskFree", "Cash", "PendingCash"]
        assert [
            rows[code]["gross_buy"] for code in ("Z", "A", "RiskFree")
        ] == pytest.approx(expected_buys)
        for original in reference["fund_advice"]:
            individual = rows[original["code"]]
            for field in (
                "current_holding",
                "target_holding",
                "executable_holding",
                "executable_weight",
            ):
                assert individual[field] == original[field]
            if original["action"] == "Buy":
                assert individual["gross_buy"] == original["amount"]
        assert projection["cash"]["cash_after"] == reference["projected_cash"]
        assert projection["fees"]["transaction_fees"] == reference["transaction_fees"]
        assert projection["settlement"]["pending_after"] == 125
        assert projection["settlement"]["new_pending"] == 0
        assert (
            projection["deviations"]["target_deviations"]
            == reference["target_deviations"]
        )
        assert (
            projection["deviations"]["group_target_deviations"]
            == reference["group_target_deviations"]
        )
        assert projection["cash"]["opening_wealth_with_contribution"] == pytest.approx(
            sum(row["executable_holding"] for row in rows.values())
            + reference["transaction_fees"],
            abs=1e-6,
            rel=0,
        )
    assert trial.data["delta"]["cash_after"] == pytest.approx(884.0)
    assert trial.data["delta"]["pending_after"] == 0
    assert trial.data["delta"]["transaction_fees"] == pytest.approx(16.0)
    assert "base_decision_hash" not in trial.model_data


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"monthly_budget": False},
        {"monthly_budget": float("nan")},
        {"monthly_budget_delta": "2000"},
        {"monthly_budget": None},
        {"monthly_budget": 0, "monthly_budget_delta": 1},
        {"monthly_budget_delta": -3100},
        {"current_cash": 50},
        {"planned_purchase_days": 31},
        {"investment_limits": [{"code": "A", "daily_used": 0}]},
        {"investment_limits": [{"code": "Z", "daily_limit": -1}]},
        {"investment_limits": [{"code": "Z"}]},
        {
            "investment_limits": [
                {"code": "Z", "daily_limit": 0},
                {"code": "Z", "monthly_limit": 0},
            ]
        },
        {"investment_limits": [{"code": "Cash", "daily_limit": 0}]},
        {"investment_limits": [{"code": "outside", "daily_limit": 0}]},
    ],
)
def test_invalid_what_if_overrides(common_recommendation, overrides):
    _, _, _, context, _ = common_recommendation
    outcome = simulate_what_if(context, {"overrides": overrides})
    assert outcome.status == "error" and outcome.error["code"] == "INVALID_INPUT"


@pytest.mark.parametrize(
    "limits",
    [
        {"daily_limit": 200},
        {"monthly_limit": None},
        {"daily_limit": None, "monthly_limit": 900},
    ],
)
def test_limit_override_preserves_explicit_fields(common_recommendation, limits):
    context = common_recommendation[3]
    overrides = {"investment_limits": [{"code": "Z", **limits}]}
    outcome = simulate_what_if(context, {"overrides": overrides})
    assert outcome.status == "ok"
    assert outcome.data["assumptions"] == overrides


def test_missing_stale_and_unconfirmed_plan_errors(
    common_recommendation, monkeypatch, tmp_path
):
    _, _, _, context, _ = common_recommendation
    args = {"overrides": {"monthly_budget_delta": 2000}}
    stale = context.model_copy(
        update={"plan": context.plan.model_copy(update={"status": "stale"})}
    )
    assert simulate_what_if(stale, args).error["code"] == "PLAN_STALE"
    unconfirmed = context.model_copy(update={"confirmed_target_weights": None})
    assert simulate_what_if(unconfirmed, args).error["code"] == "TARGET_MISMATCH"
    changed = context.model_copy(update={"confirmed_target_weights": {"Z": 1.0}})
    assert simulate_what_if(changed, args).error["code"] == "TARGET_MISMATCH"
    missing = tmp_path / "missing.sqlite"
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(missing))
    assert simulate_what_if(context, args).error["code"] == "REPLAY_UNAVAILABLE"
    assert not missing.exists()


def test_readonly_sections_legacy_reconciliation_and_history(
    common_recommendation, monkeypatch, tmp_path
):
    from agent.read_tools import SNAPSHOT_TOOL, RECONCILIATION_TOOL, HISTORY_TOOL

    path, payload, result, context, _ = common_recommendation
    with TestClient(app) as client:
        second = client.post(
            "/api/current_recommendation", json={**payload, "monthly_budget": 5000}
        ).json()
    with AuditStore(path) as store:
        for day in range(1, 5):
            date = f"2026-11-0{day}"
            store.save_actual_fill(
                result["decision_hash"],
                {"filled_at": date, "fees": day, "fills": {"Z": day}},
                date,
            )
    with sqlite3.connect(path) as sql:
        sql.execute("UPDATE decisions SET replay_json=NULL")
    original = audit_tables(path), path.read_bytes()
    stale = context.model_copy(
        update={"plan": context.plan.model_copy(update={"status": "stale"})}
    )
    for section in [
        "current",
        "assets",
        "frontier",
        "holdings_budget",
        "recommendation",
        "backtest",
    ]:
        outcome = SNAPSHOT_TOOL.execute(stale, {"section": section})
        assert outcome.status == "ok", outcome.error
        expected = {
            "current": "stale",
            "assets": "available",
            "recommendation": "stale",
        }
        assert outcome.data["status"] == expected.get(section, "unavailable")
    all_sections = RECONCILIATION_TOOL.execute(stale, {}).data
    assert all_sections["plan_status"] == "stale"
    summary = all_sections["summary"]
    assert summary["cash"]["monthly_budget"] == 3000
    assert summary["cash"]["cash_after"] == result["projected_cash"]
    assert summary["fees"]["transaction_fees"] == result["transaction_fees"]
    assert summary["settlement"]["pending_after"] == 125
    assert {r["code"] for r in summary["deviations"]["rows"]} == {
        "Z",
        "A",
        "RiskFree",
        "Cash",
        "PendingCash",
    }
    for scope in ("cash", "fees", "settlement", "deviations"):
        assert (
            RECONCILIATION_TOOL.execute(stale, {"scope": scope}).data["summary"][scope]
            == summary[scope]
        )
    history = HISTORY_TOOL.execute(context, {})
    assert history.status == "ok", history.error
    records = history.data["records"]
    assert len(records) == 2
    original_plan = next(
        r for r in records if r["decision_hash"] == result["decision_hash"]
    )
    assert original_plan["gross_buy"] == summary["cash"]["gross_buy"]
    fills = original_plan["actual_fills"]
    assert (
        fills["count"] == 5
        and fills["truncated"]
        and [r["fees"] for r in fills["items"]] == [None, 4, 3]
        and fills["latest_filled_at"].startswith("2026-11-29")
    )
    assert "actual_fills" not in history.model_data["records"][0]
    comparing = HISTORY_TOOL.execute(
        stale, {"mode": "compare", "historical_decision_hash": second["decision_hash"]}
    )
    assert comparing.data["comparison"]["delta"]["monthly_budget"] == -2000
    assert (
        HISTORY_TOOL.execute(
            context, {"mode": "compare", "historical_decision_hash": "f" * 64}
        ).error["code"]
        == "DECISION_NOT_FOUND"
    )
    for invalid in (
        {"limit": 11},
        {"limit": True},
        {"mode": "compare", "limit": 1},
        {"database": "ledger"},
    ):
        assert HISTORY_TOOL.execute(context, invalid).error["code"] == "INVALID_INPUT"
    assert (audit_tables(path), path.read_bytes()) == original
    missing = tmp_path / "absent" / "db"
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(missing))
    assert HISTORY_TOOL.execute(context, {}).data["records"] == []
    assert not missing.parent.exists()


def test_asset_cutoff_and_optional_public_status(common_recommendation, monkeypatch):
    import numpy as np
    from agent.asset_inspection import INSPECT_TOOL, ak

    _, payload, _, context, get_data = common_recommendation
    provider = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(ak, "fund_purchase_em", provider)
    deficient = INSPECT_TOOL.execute(context, {"code": "Z"}).data
    assert (
        deficient["buy_fee_rate"] == 0.01
        and deficient["investment_limit"]["daily_used"] == 10
    )
    assert all(m["value"] is None and m["reason"] for m in deficient["metrics"])
    for code in ("Cash", "PendingCash", "UNKNOWN"):
        assert (
            INSPECT_TOOL.execute(context, {"code": code}).error["code"]
            == "INVALID_INPUT"
        )
    for options in (
        {"metrics": ["correlation"]},
        {"compare_code": "A"},
        {"windows_months": [True]},
        {"metrics": ["correlation"], "compare_code": "Z"},
    ):
        assert (
            INSPECT_TOOL.execute(context, {"code": "Z", **options}).error["code"]
            == "INVALID_INPUT"
        )
    index = pd.bdate_range("2025-09-01", "2026-11-27")
    rates = np.sin(np.arange(len(index))) * 0.006 + 0.0004
    nav = pd.DataFrame(
        {"Z": np.cumprod(1 + rates), "A": np.cumprod(1 - rates), "RiskFree": 1.0},
        index=index,
    )
    nav.attrs["return_quality"] = {c: ReturnQuality("verified", True) for c in nav}
    get_data.return_value = (nav, {"Z": "Z", "A": "A"}, [])
    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=payload)
    assert response.status_code == 200, response.text
    current = context.model_copy(
        update={
            "plan": context.plan.model_copy(
                update={"decision_hash": response.json()["decision_hash"]}
            )
        }
    )
    observed = INSPECT_TOOL.execute(
        current,
        {
            "code": "Z",
            "metrics": ["return", "drawdown", "volatility", "correlation"],
            "compare_code": "A",
        },
    )
    assert observed.status == "ok", observed.error
    for m in observed.data["metrics"]:
        start = index.asof(index[-1] - pd.DateOffset(months=m["window_months"]))
        prices = nav["Z"].loc[start:]
        expect = {
            "return": prices.iloc[-1] / prices.iloc[0] - 1,
            "drawdown": (1 - prices / prices.cummax()).max(),
            "volatility": prices.pct_change().std() * np.sqrt(252),
            "correlation": -1,
        }
        assert (
            m["source"] and m["as_of"] == "2026-11-27" and m["status"] == "available"
        ), m
        assert m["value"] == pytest.approx(expect[m["metric"]], abs=1e-9)
    provider.assert_not_called()
    public = INSPECT_TOOL.execute(
        current, {"code": "Z", "include_public_status": True}
    ).data["public_status"]
    assert public["status"] == "unavailable" and public["reason"] == "provider_timeout"
    assert public["channel_status"] == "requires_channel_confirmation"
    provider.side_effect = None
    provider.return_value = pd.DataFrame(
        [{"基金代码": "Z", "申购状态": "开放", "赎回状态": "开放"}]
    )
    public = INSPECT_TOOL.execute(
        current, {"code": "Z", "include_public_status": True}
    ).data["public_status"]
    assert (
        public["status"] == "available"
        and public["purchase"] == "开放"
        and public["as_of"]
    )


@pytest.mark.parametrize("reuse", [False, True])
def test_sell_fee_and_receivables_reconcile_at_saved_cutoff(
    common_recommendation, reuse
):
    from agent.read_tools import RECONCILIATION_TOOL

    _, payload, _, context, _ = common_recommendation
    changes = {
        "exit_fund_codes": ["Z"],
        "sell_fee": {"Z": 0.02},
        "weights": {"A": 0.8, "RiskFree": 0.2},
        "reuse_settled_sale_proceeds": reuse,
    }
    with TestClient(app) as client:
        response = client.post(
            "/api/current_recommendation", json={**payload, **changes}
        )
    if reuse:
        assert response.status_code == 422 and "reuse_settled" in response.text
        return
    assert response.status_code == 200, response.text
    decision = response.json()
    plan = context.plan.model_copy(update={"decision_hash": decision["decision_hash"]})
    report = RECONCILIATION_TOOL.execute(context.model_copy(update={"plan": plan}), {})
    assert report.status == "ok", report.error
    s = report.data["summary"]
    net = 600 * (1 - 0.02)
    assert s["fees"]["sell_fees"] == pytest.approx(12)
    assert s["settlement"]["settled_sale_proceeds"] == pytest.approx(
        net if reuse else 0
    )
    assert s["settlement"]["pending_after"] == pytest.approx(
        125 + (0 if reuse else net)
    )
    assert s["cash"]["cash_after"] == pytest.approx(
        3500 - s["cash"]["gross_buy"] + (net if reuse else 0)
    )
    assert sum(r["executable_holding"] for r in s["deviations"]["rows"]) + s["fees"][
        "transaction_fees"
    ] == pytest.approx(4925, abs=1e-6, rel=0)


@pytest.mark.parametrize(
    ("changes", "expected_cash", "shortfall"),
    [
        ({"monthly_budget": 0, "available_existing_cash": 0}, 500, 0),
        (
            {
                "current_cash": 100,
                "monthly_budget": 0,
                "available_existing_cash": 0,
                "rebalance_enabled": False,
            },
            100,
            200,
        ),
        (
            {
                "investment_limits": [
                    {"code": c, "monthly_limit": 0} for c in ("A", "Z", "RiskFree")
                ]
            },
            3500,
            0,
        ),
    ],
)
def test_scenario_cash_destination_and_reserve(
    common_recommendation, changes, expected_cash, shortfall
):
    path, _, _, context, _ = common_recommendation
    before = audit_tables(path)
    outcome = simulate_what_if(context, {"overrides": changes})
    assert outcome.status == "ok", outcome.error
    plan = outcome.data["scenario"]
    assert plan["cash"]["cash_after"] == pytest.approx(expected_cash)
    assert plan["cash"]["cash_reserve_shortfall"] == pytest.approx(shortfall)
    assert (
        plan["cash"]["gross_buy"] == 0 and plan["settlement"]["opening_pending"] == 125
    )
    assert plan["settlement"]["pending_after"] == pytest.approx(
        200 if shortfall else 125
    )
    if changes.get("investment_limits"):
        assert (
            plan["cash"]["unspent_destination"] == "Cash"
            and plan["cash"]["recheck_condition"]
        )
    assert audit_tables(path) == before


@pytest.mark.parametrize("case", ["degraded", "pending", "solver"])
def test_fallback_or_pending_replays_keep_cash_and_trades_auditable(
    common_recommendation, monkeypatch, case
):
    from types import SimpleNamespace
    from core import execution_optimizer

    path, payload, _, context, get_data = common_recommendation
    changed = dict(payload)
    if case == "degraded":
        get_data.side_effect = OSError("offline fixture")
    elif case == "pending":
        changed.update(
            exit_fund_codes=["Z"],
            pending_sell_amounts={"Z": 600},
            weights={"A": 0.8, "RiskFree": 0.2},
        )
    else:
        changed.update(substitute_for={"A": "Z"}, weights={"Z": 0.8, "RiskFree": 0.2})
        failed = Mock(
            return_value=SimpleNamespace(
                success=False, message="fixture solver failure", x=None
            )
        )
        covariance = pd.DataFrame(
            [[0.02, 0.01], [0.01, 0.03]], index=["Z", "A"], columns=["Z", "A"]
        )
        monkeypatch.setattr(
            routes, "build_execution_covariance", lambda *args, **kwargs: covariance
        )
        monkeypatch.setattr(execution_optimizer, "minimize", failed)
    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=changed)
    assert response.status_code == 200, response.text
    result = response.json()
    saved = context.model_copy(
        update={
            "confirmed_target_weights": changed["weights"],
            "plan": context.plan.model_copy(
                update={"decision_hash": result["decision_hash"]}
            ),
        }
    )
    before = audit_tables(path)
    trial = simulate_what_if(saved, {"overrides": {"monthly_budget_delta": 2000}})
    assert trial.status == "ok", trial.error
    assert audit_tables(path) == before
    for s in (trial.data["baseline"], trial.data["scenario"]):
        assert s["cash"]["cash_after"] >= s["cash"]["minimum_cash_reserve"]
        assert abs(s["constraint_residuals"]["accounting_error"]) <= 1e-6
        assert s["cash"]["opening_wealth_with_contribution"] == pytest.approx(
            sum(row["executable_holding"] for row in s["rows"])
            + s["fees"]["transaction_fees"],
            abs=1e-6,
            rel=0,
        )
        if case == "degraded":
            assert s["decision_readiness"] == "research_only" and s["warnings"]
        if case == "pending":
            assert (
                next(row for row in s["rows"] if row["code"] == "Z")["gross_sell"] == 0
            )
    if case == "solver":
        assert failed.called
        for side in ("baseline", "scenario"):
            for output in (trial.data, trial.model_data):
                assert output[side]["fallback_used"] is True
                assert output[side]["allocation_status"] == "fallback_solver_failure"
