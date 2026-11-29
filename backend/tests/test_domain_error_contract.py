import pytest
from fastapi.testclient import TestClient

from core import data
from main import app

from .mock_data import mock_fund_name_em


FUND_CODES = {"fund_codes": ["000001"]}
ANALYSIS = {**FUND_CODES, "fund_fees": {}}
RECOMMENDATION = {
    **FUND_CODES,
    "weights": {"000001": 1.0},
    "monthly_budget": 100.0,
}
BACKTEST = {
    **ANALYSIS,
    "weights": {"000001": 1.0},
    "start_date": "2023-01-15",
    "end_date": "2023-03-15",
    "monthly_investment": 100.0,
}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(tmp_path / "audit.sqlite3"))
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/analyze", ANALYSIS),
        ("/api/current_recommendation", RECOMMENDATION),
        ("/api/backtest_strategies", BACKTEST),
    ],
)
def test_invalid_strategy_preserves_bad_request(client, path, payload):
    response = client.post(path, json={**payload, "estimation_window": 5})
    assert response.status_code == 400
    assert response.json() == {"detail": "estimation_window must be >= 6"}


def test_invalid_weights_preserve_bad_request(client):
    response = client.post(
        "/api/current_recommendation",
        json={**RECOMMENDATION, "weights": {"000001": 0.5}},
    )
    assert response.status_code == 400
    assert response.json() == {"detail": "weights must sum to 1 (received 0.50000000)"}


def fail_fund_list():
    raise OSError("fund list unavailable")


def fail_nav(code, fund_type):
    raise OSError("NAV unavailable")


@pytest.mark.parametrize(
    ("source", "status", "detail"),
    [
        (
            "fund_list",
            500,
            "Failed to initialize fund list cache: fund list unavailable",
        ),
        ("nav", 400, "获取基金 000001 的净值数据时发生错误: NAV unavailable"),
    ],
)
def test_market_failure_preserves_errors_and_recommendation_fallback(
    client, monkeypatch, source, status, detail
):
    failing_requests = [
        ("/api/analyze", ANALYSIS),
        ("/api/backtest_strategies", BACKTEST),
    ]
    if source == "fund_list":
        monkeypatch.setattr(data, "FUND_LIST_CACHE", None)
        monkeypatch.setattr(data.ak, "fund_name_em", fail_fund_list)
        failing_requests.append(("/api/fund_names", FUND_CODES))
    else:
        monkeypatch.setattr(
            data, "FUND_LIST_CACHE", mock_fund_name_em().set_index("基金代码")
        )
        monkeypatch.setattr(data, "_get_fund_nav", fail_nav)

    for path, payload in failing_requests:
        response = client.post(path, json=payload)
        assert response.status_code == status, path
        assert response.json() == {"detail": detail}, path

    response = client.post("/api/current_recommendation", json=RECOMMENDATION)
    assert response.status_code == 200
    payload = response.json()
    assert payload["fallback_used"] is True
    assert (
        f"行情不可用；按已确认目标安排资金，未使用行情预测：{status}: {detail}"
        in (payload["warnings"])
    )
