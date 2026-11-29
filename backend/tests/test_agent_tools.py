import sqlite3
from unittest.mock import Mock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from agent.simulation import SIMULATION_TOOL, simulate_what_if
from agent.tools import execute_bounded
from agent.workbench_context import WorkbenchContext
from api import routes
from core.audit_store import AuditStore
from core.domain import ReturnQuality
from main import app


@pytest.fixture
def common_recommendation(monkeypatch, tmp_path):
    path = tmp_path / "audit.sqlite3"
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(path))
    nav = pd.DataFrame(
        {"Z": [1.0, 1.01], "A": [1.0, 1.01], "RiskFree": [1.0, 1.01]},
        index=pd.to_datetime(["2026-11-26", "2026-11-27"]),
    )
    nav.attrs["return_quality"] = {
        code: ReturnQuality("verified", True) for code in nav.columns
    }
    clock = Mock(wraps=pd)
    clock.Timestamp.now.return_value = pd.Timestamp("2026-11-29T12:00:00+08:00")
    monkeypatch.setattr(routes, "pd", clock)
    get_data = Mock(return_value=(nav, {"Z": "Fund Z", "A": "Fund A"}, []))
    monkeypatch.setattr(routes, "get_fund_data", get_data)
    payload = {
        "fund_codes": ["Z", "A"],
        "weights": {"Z": 0.45, "A": 0.35, "RiskFree": 0.20},
        "current_holdings": {"Z": 600.0, "A": 400.0, "RiskFree": 300.0},
        "current_cash": 500.0,
        "available_existing_cash": 100.0,
        "pending_sale_proceeds": 125.0,
        "monthly_budget": 3000.0,
        "minimum_cash_reserve": 300.0,
        "buy_fee": {"Z": 0.01, "A": 0.02, "RiskFree": 0.005},
        "fund_investment_limits": {
            "Z": {
                "daily_limit": 100.0,
                "monthly_limit": 1250.0,
                "daily_used": 10.0,
                "monthly_used": 50.0,
            }
        },
        "asset_categories": {"Z": "equity", "A": "bond", "RiskFree": "cash_equivalent"},
    }
    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assets = [
        {
            "code": code,
            "name": result["fund_names"].get(code),
            "category": category,
            "substitute_for": None,
        }
        for code, category in result["asset_categories"].items()
    ]
    context = WorkbenchContext.model_validate(
        {
            "version": 1,
            "language": "zh",
            "stage": "recommendation",
            "assets": assets,
            "confirmed_target_weights": payload["weights"],
            "plan": {
                "status": "current",
                "decision_hash": result["decision_hash"],
                "meta": {"assets": assets},
            },
            "analysis": None,
            "budget": None,
            "backtest": None,
        }
    )
    with AuditStore(path) as store:
        store.save_actual_fill(
            result["decision_hash"], {"fills": {"Z": 10.0}}, clock.Timestamp.now()
        )
    return path, payload, result, context, get_data


def audit_tables(path):
    with sqlite3.connect(path) as conn:
        return {
            "market_snapshots": conn.execute(
                "SELECT * FROM market_snapshots ORDER BY data_hash"
            ).fetchall(),
            "decisions": conn.execute(
                "SELECT * FROM decisions ORDER BY decision_hash"
            ).fetchall(),
            "actual_fills": conn.execute(
                "SELECT * FROM actual_fills ORDER BY id"
            ).fetchall(),
        }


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
        (trial.data["baseline"], result, [1200, 1207.42, 608.02]),
        (trial.data["scenario"], independent, [1200, 1921.42, 1010.02]),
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
