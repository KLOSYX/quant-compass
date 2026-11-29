import json
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from agent.asset_inspection import _window_metric
from agent.read_tools import HISTORY_TOOL, RECONCILIATION_TOOL
from agent.tools import ToolCall, execute_bounded
from core.audit_store import AuditStore
from core.decision_replay import replay_decision
from main import app
from tests import agent_fixtures

common_recommendation = agent_fixtures.common_recommendation


@pytest.mark.parametrize(
    "zone,dates",
    [
        ("America/New_York", ["2026-10-30", "2026-11-27"]),
        ("Australia/Lord_Howe", ["2026-04-04", "2026-04-07"]),
    ],
)
def test_replay_preserves_every_observed_offset_and_instant(
    common_recommendation, zone, dates
):
    path, payload, _, _, provider = common_recommendation
    nav, names, warnings = provider.return_value
    original = pd.DatetimeIndex(dates, tz=zone)
    assert original[0].utcoffset() != original[1].utcoffset()
    nav = nav.set_axis(original)
    provider.return_value = nav, names, warnings
    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=payload)
    assert response.status_code == 200
    saved = response.json()
    replay = replay_decision(saved["decision_hash"], path=path)
    market = replay.decision_input.market_snapshot
    assert market.data_hash == saved["market_snapshot_hash"]
    for source in (market.price_series, market.total_return_series):
        axis = source["Z"].values.index
        assert (
            axis.map(pd.Timestamp.isoformat).tolist()
            == original.map(pd.Timestamp.isoformat).tolist()
        )


def test_annualized_risk_and_correlation_require_joint_daily_intervals():
    dates = pd.to_datetime(["2026-10-27", "2026-10-28", "2026-11-27"])
    values = pd.Series([1, 1.01, 1.515], index=dates)
    peer = pd.Series([1, 1.03, 1.09], index=dates)
    for metric in ("volatility", "correlation"):
        result, reason = _window_metric(metric, values, peer, dates[0], dates[-1])
        assert result is None and reason
    # The large gap must also be excluded when sufficient daily samples remain.
    values.loc[pd.Timestamp("2026-11-30")] = values.iloc[-1] * 1.03
    result, reason = _window_metric(
        "volatility", values, None, dates[0], values.index[-1]
    )
    assert reason is None and result == pytest.approx(
        pd.Series([0.01, 0.03]).std() * 252**0.5
    )


@pytest.mark.parametrize("scope", ["all", "deviations"])
def test_cloud_reconciliation_only_sends_per_asset_differences(
    common_recommendation, scope
):
    _, payload, _, context, _ = common_recommendation
    result = execute_bounded(RECONCILIATION_TOOL, context, {"scope": scope})
    call = ToolCall.from_action(
        SimpleNamespace(name=RECONCILIATION_TOOL.name, call_id="call", turn_id="turn"),
        result,
    )
    local = call.browser_card()["data"]["summary"]["deviations"]["rows"]
    assert (
        next(r for r in local if r["code"] == "A")["current_holding"]
        == payload["current_holdings"]["A"]
    )
    wire = json.loads(call.upstream_event()["output"])
    rows = wire["summary"]["deviations"]["rows"]
    assert len(rows) == len(local)
    assert all(set(r) == {"code", "bucket", "target_deviation"} for r in rows)
    assert "current_holding" not in json.dumps(wire)


def test_history_orders_production_and_legacy_fill_dates_together(
    common_recommendation,
):
    path, _, result, context, _ = common_recommendation
    key = result["decision_hash"]
    with AuditStore(path) as store:
        store.save_actual_fill(
            key, {"filled_at": "2026-11-28", "fills": {"A": 15}}, "2026-12-02"
        )
    with TestClient(app) as client:
        response = client.post(
            "/api/actual_fills",
            json={
                "decision_hash": key,
                "filled_at": "2026-11-30",
                "fills": {"Z": 22},
                "fees": {"Z": 0.2},
            },
        )
    assert response.status_code == 200
    before = path.read_bytes()
    fills = HISTORY_TOOL.execute(context, {}).data["records"][0]["actual_fills"]
    assert fills["latest_filled_at"] == "2026-11-30" and fills["count"] == 3
    assert [r["filled_at"][:10] for r in fills["items"]] == [
        "2026-11-30",
        "2026-11-29",
        "2026-11-28",
    ]
    assert fills["items"][0]["fees"] == {"Z": 0.2}
    assert path.read_bytes() == before
