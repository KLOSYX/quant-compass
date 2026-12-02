import json
import sqlite3
from dataclasses import replace
from datetime import date, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api import routes
from core.audit_store import AuditStore, AuditUnavailable, read_audit_decision
from core.decision import (
    DecisionInput,
    ExecutionContext,
    PortfolioState,
    StrategySpec,
    decide,
)
from core.decision_replay import ReplayError, apply_overrides, replay_decision
from core.domain import (
    AssetPriceSeries,
    AssetTotalReturnSeries,
    CorporateAction,
    MarketSnapshot,
    ReturnQuality,
    SubstitutionGroup,
    canonical_hash,
)
from main import app


@pytest.fixture
def recommendation_fixture(monkeypatch, tmp_path):
    path = tmp_path / "audit ä#test.sqlite3"
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(path))
    nav = pd.DataFrame(
        {"Z": [1.12], "B": [2.04], "A": [0.98], "RiskFree": [1.00]},
        index=pd.to_datetime(["2026-11-27"]),
    )
    clock = Mock(wraps=pd)
    clock.Timestamp.now.return_value = pd.Timestamp("2026-11-29T09:15:00Z")
    monkeypatch.setattr(routes, "pd", clock)
    monkeypatch.setattr(
        routes, "get_fund_data", lambda *a, **kw: (nav, {"Z": "Fund Z"}, [])
    )
    payload = {
        "fund_codes": ["Z", "B", "A"],
        "weights": {"A": 0.50, "Z": 0.30, "RiskFree": 0.20},
        "current_holdings": {"B": 10.0, "Z": 200.0, "A": 400.0, "RiskFree": 70.0},
        "fund_investment_limits": {"A": {"daily_limit": 120.0, "monthly_used": 20.0}},
        "asset_categories": {"Z": "bond", "A": "equity"},
        "substitute_for": {"B": "A"},
        "buy_fee": {"Z": 0.01, "A": 0.02, "RiskFree": 0.005},
        "current_cash": 300.0,
        "monthly_budget": 1800.0,
        "available_existing_cash": 140.0,
        "minimum_cash_reserve": 200.0,
        "pending_sale_proceeds": 100.0,
        "rebalance_enabled": False,
        "planned_purchase_days": 4,
    }
    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=payload)
    assert response.status_code == 200, response.text
    return path, payload, response.json()


def test_complete_current_recommendation_response(recommendation_fixture):
    _, _, result = recommendation_fixture
    snapshot = (
        Path(__file__).with_name("snapshots") / "current_recommendation_replay.json"
    )
    assert result == json.loads(snapshot.read_text(encoding="utf-8"))


@pytest.fixture
def audited_input(tmp_path):
    path = tmp_path / "audit.sqlite3"
    offset = timezone(timedelta(hours=8))
    as_of = pd.Timestamp("2026-11-29T09:15:00", tz=offset)
    index = pd.date_range("2026-11-25", periods=3, tz=offset)
    codes = ("Z", "B", "A", "RiskFree")
    snapshot = MarketSnapshot(
        price_series={
            code: AssetPriceSeries(
                code,
                pd.Series([1.0, 1.02, 1.03], index=index, name=code),
                "synthetic",
                as_of,
            )
            for code in codes
        },
        total_return_series={
            code: AssetTotalReturnSeries(
                code, pd.Series([1.0, 1.02, 1.04], index=index, name=code), "synthetic"
            )
            for code in codes
        },
        corporate_actions=(
            CorporateAction(
                "Z", "cash_distribution", payment_date=index[1], cash_per_share=0.02
            ),
        ),
        return_quality={
            code: ReturnQuality(
                "verified",
                True,
                warnings=("source_warning",),
                reconciliation_precision_basis=("observed",),
            )
            for code in codes
        },
        fetched_at=as_of,
        available_at={code: as_of for code in codes},
        source="synthetic",
    )
    covariance_labels = ["A", "Z", "B"]
    decision_input = DecisionInput(
        as_of,
        PortfolioState({"B": 10.0, "Z": 200.0, "A": 400.0, "RiskFree": 70}, cash=300),
        snapshot,
        StrategySpec(
            "fixed-weight:fixed_weight:v2", {"A": 0.50, "Z": 0.30, "RiskFree": 0.20}
        ),
        ExecutionContext(
            monthly_budget=1800,
            planned_purchase_days=4,
            planned_purchase_dates=(date(2026, 11, 29), date(2026, 11, 30)),
            business_date=date(2026, 11, 29),
            execution_covariance=pd.DataFrame(
                [[0.04, 0.02, 0.01], [0.02, 0.05, 0.01], [0.01, 0.01, 0.045]],
                index=covariance_labels,
                columns=covariance_labels,
            ),
            substitution_groups=(SubstitutionGroup("primary:A", "A", ("B",), 1000),),
            investment_limits={
                "A": {
                    "daily_limit": 120.0,
                    "monthly_limit": None,
                    "daily_used": 50.0,
                    "monthly_used": 20.0,
                    "limit_basis": "net_asset_add",
                }
            },
            buy_fees={"A": 0.02, "RiskFree": 0.005},
            sell_fees={"B": 0.01},
            minimum_cash_reserve=200,
            available_existing_cash=140,
            pending_sale_proceeds=100,
            pending_sell_amounts={"A": 20.0},
            redemption_limits={"A": 40.0},
            rebalance_enabled=False,
        ),
    )
    result = decide(decision_input)
    with AuditStore(path) as store:
        store.save_snapshot(snapshot, as_of)
        decision_hash = store.save_decision(
            decision_input,
            result,
            as_of,
            unique_fund_codes=("Z", "B", "A"),
            project_risk_free=True,
        )
    return path, decision_hash, decision_input, result


def test_reconstructs_exact_calculation_order_and_input(audited_input):
    path, key, original, result = audited_input
    replay = replay_decision(key, path=path)
    restored = replay.decision_input
    assert canonical_hash(original) == canonical_hash(restored)
    assert canonical_hash(result) == canonical_hash(replay.result)
    assert tuple(restored.portfolio_state.holdings) == ("B", "Z", "A", "RiskFree")
    for field in (
        "price_series",
        "total_return_series",
        "return_quality",
        "available_at",
    ):
        assert tuple(getattr(restored.market_snapshot, field)) == (
            "Z",
            "B",
            "A",
            "RiskFree",
        )
    assert restored.as_of.utcoffset() == timedelta(hours=8)
    pd.testing.assert_frame_equal(
        original.execution_context.execution_covariance,
        restored.execution_context.execution_covariance,
    )
    pd.testing.assert_series_equal(
        original.market_snapshot.price_series["Z"].values,
        restored.market_snapshot.price_series["Z"].values,
        check_freq=False,
    )
    assert (
        restored.execution_context.planned_purchase_dates
        == original.execution_context.planned_purchase_dates
    )
    assert type(restored.execution_context.business_date) is date
    assert (
        restored.market_snapshot.corporate_actions
        == original.market_snapshot.corporate_actions
    )


def test_override_preserves_dates_and_usage(audited_input):
    path, key, _, _ = audited_input
    base = replay_decision(key, path=path).decision_input
    with pytest.raises(ReplayError, match="saved schedule"):
        apply_overrides(base, {"planned_purchase_days": 3})
    scenario = apply_overrides(
        base,
        {
            "monthly_budget_delta": 2000,
            "investment_limits": [{"code": "A", "daily_limit": None}],
        },
    )
    assert scenario.execution_context.monthly_budget == 3800
    assert scenario.execution_context.investment_limits["A"] == {
        "daily_limit": None,
        "monthly_limit": None,
        "daily_used": 50.0,
        "monthly_used": 20.0,
        "limit_basis": "net_asset_add",
    }
    assert base.execution_context.investment_limits["A"]["daily_limit"] == 120


def test_hash_collision_with_different_order_stays_unreplayable(audited_input):
    path, key, base, result = audited_input
    alternate = replace(
        base,
        portfolio_state=replace(
            base.portfolio_state,
            holdings=dict(reversed(list(base.portfolio_state.holdings.items()))),
        ),
    )
    with AuditStore(path) as store:
        for candidate in (alternate, base):
            assert key == store.save_decision(
                candidate,
                result,
                base.as_of,
                unique_fund_codes=("Z", "B", "A"),
                project_risk_free=True,
            )
    assert read_audit_decision(key, path=path) is not None
    with pytest.raises(ReplayError) as exc:
        replay_decision(key, path=path)
    assert exc.value.code == "REPLAY_UNAVAILABLE"


def test_missing_db_and_v1_ledger_reads_do_not_migrate(tmp_path):
    path = tmp_path / "nested" / "audit.sqlite3"
    assert read_audit_decision("legacy", path=path) is None
    assert not path.parent.exists()
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """CREATE TABLE schema_meta(version INTEGER);
               INSERT INTO schema_meta VALUES(1);
               CREATE TABLE decisions(decision_hash, strategy_policy_id, input_json, result_json, created_at);
               INSERT INTO decisions VALUES('legacy','old','{}','{}','now');
               CREATE TABLE market_snapshots(data_hash, payload_json, created_at);"""
        )
    original = path.read_bytes()
    assert read_audit_decision("legacy", path=path).replay_json is None
    with pytest.raises(ReplayError) as exc:
        replay_decision("legacy", path=path)
    assert exc.value.code == "REPLAY_UNAVAILABLE"
    assert path.read_bytes() == original
    with AuditStore(path) as store:
        assert store.connection.execute(
            "SELECT version FROM schema_meta"
        ).fetchone() == (2,)
    assert read_audit_decision("legacy", path=path).replay_json is None


def test_corrupt_replay_fails_closed(audited_input):
    path, key, _, _ = audited_input
    with sqlite3.connect(path) as conn:
        conn.execute(
            'UPDATE decisions SET input_json = \'{"as_of":null,"as_of":null}\''
        )
    with pytest.raises(ReplayError) as exc:
        replay_decision(key, path=path)
    assert exc.value.code == "REPLAY_MISMATCH"
    missing_schema = path.with_name("invalid.sqlite")
    with sqlite3.connect(missing_schema) as conn:
        conn.execute("CREATE TABLE other (id)")
    with pytest.raises(AuditUnavailable):
        read_audit_decision(key, path=missing_schema)


def test_snapshot_and_result_are_bound_to_the_same_decision(audited_input):
    path, key, _, _ = audited_input
    with sqlite3.connect(path) as conn:
        payload = conn.execute("SELECT payload_json FROM market_snapshots").fetchone()[
            0
        ]
        changed = {**json.loads(payload), "source": "unexpected source"}
        conn.execute(
            "UPDATE market_snapshots SET payload_json = ?", (json.dumps(changed),)
        )
    with pytest.raises(ReplayError) as exc:
        replay_decision(key, path=path)
    assert exc.value.code == "REPLAY_MISMATCH"

    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE market_snapshots SET payload_json = ?", (payload,))
        conn.execute("UPDATE decisions SET result_json = '{}'")
    with pytest.raises(ReplayError) as exc:
        replay_decision(key, path=path)
    assert exc.value.code == "REPLAY_MISMATCH"


def test_replay_and_simulation_apply_trim_policy(audited_input):
    from agent.simulation import Overrides, WHAT_IF_PARAMETERS
    from pydantic import ValidationError

    path, key, base, _ = audited_input
    replayed = replay_decision(key, path=path)
    for mode in ("to_target", "to_band"):
        parsed = Overrides(rebalance_trim_mode=mode)
        scenario = apply_overrides(
            replayed.decision_input, parsed.model_dump(exclude_unset=True)
        )
        result = decide(scenario)
        assert (
            result.execution_plan.allocation_diagnostics["rebalancing"]["trim_mode"]
            == mode
        )
    assert base.execution_context.rebalance_trim_mode == "to_band"
    schema = WHAT_IF_PARAMETERS["properties"]["overrides"]["properties"][
        "rebalance_trim_mode"
    ]
    assert set(schema["enum"]) == {"to_target", "to_band"}
    with pytest.raises(ValidationError):
        Overrides(rebalance_trim_mode="invalid")


def test_prior_engine_result_remains_readable_without_running_new_policy(audited_input):
    from core.decision_replay import recorded_decision

    path, key, _, _ = audited_input
    row = read_audit_decision(key, path=path)
    saved_input, saved_result = json.loads(row.input_json), json.loads(row.result_json)
    del saved_input["execution_context"]["rebalance_trim_mode"]
    saved_input["execution_context"]["group_rebalance_trim_mode"] = "to_target"
    saved_result["decision_engine_version"] = "4.2"
    old_key = canonical_hash({"input": saved_input, "result": saved_result})
    with sqlite3.connect(path) as sql:
        sql.execute(
            "UPDATE decisions SET decision_hash=?,input_json=?,result_json=? WHERE decision_hash=?",
            (old_key, json.dumps(saved_input), json.dumps(saved_result), key),
        )
    historical = recorded_decision(read_audit_decision(old_key, path=path))
    assert historical.result.decision_engine_version == "4.2"
    assert (
        historical.decision_input.execution_context.rebalance_trim_mode == "to_target"
    )
    with pytest.raises(ReplayError) as exc:
        replay_decision(old_key, path=path)
    assert exc.value.code == "REPLAY_UNAVAILABLE"
