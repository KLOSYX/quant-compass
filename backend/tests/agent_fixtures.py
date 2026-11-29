"""Synthetic account, market cutoff and audit ledger shared by agent tests."""

import sqlite3
from unittest.mock import Mock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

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
