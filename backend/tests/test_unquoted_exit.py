"""An exited, unheld fund cannot remove another asset's usable market history."""

from datetime import date

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from agent.asset_inspection import INSPECT_TOOL
from agent.workbench_context import WorkbenchContext
from core import data
from core.decision_replay import replay_decision
from core.domain import (
    NO_OBSERVATIONS_AT_CUTOFF,
    ReturnQuality,
    required_return_quality,
)
from main import app


def test_cutoff_of_unquoted_exit_preserves_active_account(monkeypatch, tmp_path):
    path = tmp_path / "synthetic.db"
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(path))
    codes = ["A", "X"]
    names = pd.DataFrame({"基金简称": codes, "基金类型": ["股票型"] * 2}, index=codes)
    monkeypatch.setattr(data, "_get_fund_list", lambda: names)
    decision_time = pd.Timestamp("2025-11-20T10:00Z")
    build = data.build_market_snapshot

    def archive(**kwargs):
        kwargs["fetched_at"] = decision_time
        return build(**kwargs)

    monkeypatch.setattr(data, "build_market_snapshot", archive)
    monkeypatch.setattr(
        pd.Timestamp, "now", staticmethod(lambda tz: decision_time.tz_convert(tz))
    )
    a_dates = pd.bdate_range("2024-01-01", "2025-10-31")
    a = pd.Series(
        2 + np.arange(len(a_dates)) * 0.001 + np.sin(np.arange(len(a_dates))) * 0.01,
        index=a_dates,
    )
    a.attrs["return_quality"] = ReturnQuality(
        "verified", True, availability_quality="observed"
    )
    holdings = {"A": 1000.0, "X": 0.0}
    shared = {
        "fund_codes": codes,
        "weights": {"A": 1.0, "X": 0.0},
        "exit_fund_codes": ["X"],
    }
    assets = [
        {"code": c, "name": c, "category": "equity", "substitute_for": None}
        for c in codes
    ]
    outcomes = []
    with TestClient(app) as client:
        for x_start in ("2025-10-22", "2025-11-03"):
            x = pd.Series([11.0, 12.0, 14.0], index=pd.bdate_range(x_start, periods=3))
            x.attrs = dict(a.attrs)
            monkeypatch.setattr(
                data, "_get_fund_nav", lambda code, kind: {"A": a, "X": x}[code].copy()
            )
            history = client.post(
                "/api/backtest_strategies",
                json={
                    **shared,
                    "start_date": "2024-02-01",
                    "end_date": "2025-10-31",
                    "initial_holdings": holdings,
                    "initial_cash": 100.0,
                    "monthly_investment": 100.0,
                    "include_walk_forward": False,
                    "fund_fees": {},
                },
            )
            assert history.status_code == 200, history.text
            fixed = history.json()["fixed_target"]
            response = client.post(
                "/api/current_recommendation",
                json={
                    **shared,
                    "current_holdings": holdings,
                    "current_cash": 100.0,
                    "monthly_budget": 100.0,
                },
            )
            assert response.status_code == 200, response.text
            plan = response.json()
            key = plan["decision_hash"]
            snapshot = replay_decision(key, path=path).decision_input.market_snapshot
            assert snapshot.price_series["A"].values.index[-1].date() == date(
                2025, 10, 31
            )
            context = WorkbenchContext.model_validate(
                {
                    "version": 1,
                    "language": "en",
                    "stage": "recommendation",
                    "assets": assets,
                    "confirmed_target_weights": shared["weights"],
                    "plan": {
                        "status": "current",
                        "decision_hash": key,
                        "meta": {"assets": assets},
                    },
                    "analysis": None,
                    "budget": None,
                    "backtest": None,
                }
            )

            def volatility(code):
                outcome = INSPECT_TOOL.execute(
                    context,
                    {"code": code, "windows_months": [1], "metrics": ["volatility"]},
                )
                assert outcome.status == "ok"
                return outcome.data["metrics"][0]

            metric = volatility("A")
            assert metric["status"] == "available" and metric["as_of"] == "2025-10-31"
            assert metric["value"] > 0 and metric["source"] == "akshare:eastmoney"
            assert plan["projected_account_risk"]["observations"] > 0
            assert (
                plan["decision_readiness"] == "manual_review_required"
                and not plan["fallback_used"]
            )
            outcomes.append(
                (
                    fixed["execution"],
                    fixed["final_value"],
                    plan["projected_account_risk"],
                    metric,
                )
            )
            if x_start == "2025-11-03":
                assert snapshot.price_series["X"].values.empty
                assert snapshot.total_return_series["X"].values.empty
                assert snapshot.return_quality["X"].status == "unsupported"
                missing = volatility("X")
                assert missing["as_of"] is None
                assert (
                    missing["value"] is None
                    and missing["reason"] == NO_OBSERVATIONS_AT_CUTOFF
                )
            else:
                assert snapshot.price_series["X"].values.index.equals(x.index)
    assert outcomes[0] == outcomes[1]


def test_missing_history_is_still_required_for_a_holding_target_or_open_fund():
    quality = {
        "X": ReturnQuality("unsupported", False, warnings=(NO_OBSERVATIONS_AT_CUTOFF,))
    }
    assert required_return_quality(quality, ["X"], {}, {}) == {}
    for exits, holdings, weights in (
        (["X"], {"X": 2}, {}),
        (["X"], {}, {"X": 1}),
        ([], {}, {}),
    ):
        assert required_return_quality(quality, exits, holdings, weights) == quality
