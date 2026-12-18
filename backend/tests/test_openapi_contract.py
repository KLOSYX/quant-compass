import json
import os
import re
from contextlib import nullcontext
from difflib import unified_diff
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from api import routes
from core.audit_store import AuditStore
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from main import app

SNAPSHOT = Path(__file__).with_name("snapshots") / "openapi_contract.json"
UPDATE_COMMAND = (
    "UPDATE_OPENAPI_SNAPSHOT=1 uv run --extra test "
    "python -m pytest tests/test_openapi_contract.py"
)
OPERATION_DOCUMENTATION = {"description", "summary"}
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
FUND_CODE = "000001"
FUND_NAME = "Contract fixture fund"
DECISION_HASH = "contract-decision"
DATE_KEY = re.compile(r"[0-9]{4}-[0-9]{2}(?:-([0-9]{2}))?")
JSON_TYPES = {
    dict: "object",
    list: "array",
    str: "string",
    bool: "boolean",
    int: "number",
    float: "number",
    type(None): "null",
}


def normalize_contract(openapi):
    paths = {}
    for path, item in openapi["paths"].items():
        operations = {}
        for method, value in item.items():
            # The development HTML landing page is replaced by a static mount in production.
            if (path, method) == ("/", "get") and value.get(
                "operationId"
            ) == "development_root__get":
                continue
            if method in HTTP_METHODS:
                operations[method] = {
                    key: entry
                    for key, entry in value.items()
                    if key not in OPERATION_DOCUMENTATION
                }
            elif method not in {"description", "summary"}:
                operations[method] = value
        if operations:
            paths[path] = operations

    return {
        "openapi": openapi["openapi"],
        "paths": paths,
        **{
            key: openapi[key]
            for key in ("components", "security", "servers", "webhooks")
            if key in openapi
        },
    }


def serialize(contract):
    return json.dumps(contract, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


@pytest.fixture
def contract_client(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANT_COMPASS_ETF_DB_PATH", str(tmp_path / "absent.sqlite3"))
    monkeypatch.setenv("QUANT_COMPASS_ETF_ZIP_DIR", str(tmp_path))
    dates = pd.date_range("2023-01-31", periods=24, freq="ME")
    nav = pd.DataFrame(
        {
            FUND_CODE: [
                1 + month * 0.01 + month % 2 * 0.02 for month in range(len(dates))
            ]
        },
        index=dates,
    )
    fund_names = {FUND_CODE: FUND_NAME}
    fixed_time = pd.Timestamp("2025-01-02T02:00:00Z")

    def get_fund_data(fund_codes, start_date, end_date, risk_free_rate):
        return nav.loc[str(start_date) : str(end_date)].copy(), fund_names.copy(), []

    store = Mock(spec=AuditStore)
    store.save_decision.return_value = DECISION_HASH
    monkeypatch.setattr(routes, "default_audit_store", lambda: nullcontext(store))
    monkeypatch.setattr(routes, "get_fund_data", get_fund_data)
    monkeypatch.setattr(routes, "get_fund_names", lambda codes: fund_names.copy())
    monkeypatch.setattr(
        pd.Timestamp, "now", staticmethod(lambda tz=None: fixed_time.tz_convert(tz))
    )

    with TestClient(app) as client:
        yield client


def iter_response_types(value, prefix=""):
    if prefix:
        yield prefix, JSON_TYPES[type(value)]
    if isinstance(value, dict):
        for key, item in value.items():
            # Map keys from fixture data are not field names. Preserve month/day
            # granularity and the fields inside each map entry.
            if key == FUND_CODE:
                key = "{fund_code}"
            elif match := DATE_KEY.fullmatch(key):
                key = "{date}" if match[1] else "{month}"
            path = f"{prefix}.{key}" if prefix else key
            yield from iter_response_types(item, path)
    elif isinstance(value, list):
        for item in value:
            yield from iter_response_types(item, f"{prefix}[]")


def response_field_types(payload):
    types_by_path = {}
    for path, json_type in iter_response_types(payload):
        types_by_path.setdefault(path, set()).add(json_type)
    return {
        path: next(iter(types)) if len(types) == 1 else sorted(types)
        for path, types in types_by_path.items()
    }


def observed_success_fields(client):
    funds = {"fund_codes": [FUND_CODE]}
    analysis = {
        **funds,
        "fund_fees": {},
        "start_date": "2023-01-01",
        "end_date": "2024-12-31",
    }
    weights = {FUND_CODE: 1.0}
    cases = {
        "/api/actual_fills": {
            "standard": {
                "decision_hash": DECISION_HASH,
                "filled_at": "2025-01-02",
                "fills": {FUND_CODE: 100.0},
            }
        },
        "/api/analyze": {
            "standard": analysis,
            "insufficient_history": {**analysis, "start_date": "2024-12-01"},
        },
        "/api/check_history": {"standard": analysis},
        "/api/backtest_strategies": {
            "standard": {**analysis, "weights": weights, "monthly_investment": 100.0}
        },
        "/api/current_recommendation": {
            "standard": {**funds, "weights": weights, "monthly_budget": 100.0},
            "overweight_hold": {
                **funds,
                "weights": {FUND_CODE: 0.6, "RiskFree": 0.4},
                "current_holdings": {"RiskFree": 1000.0},
                "monthly_budget": 100.0,
                "rebalance_enabled": False,
            },
        },
        "/api/fund_names": {"standard": funds},
    }

    catalog = client.get("/api/offline_etfs")
    assert catalog.status_code == 200
    observed = {
        "/api/offline_etfs": {"missing_catalog": response_field_types(catalog.json())}
    }
    for path, scenarios in cases.items():
        observed[path] = {}
        for scenario, request in scenarios.items():
            response = client.post(path, json=request)
            assert response.status_code == 200, (
                f"POST {path} ({scenario}) returned {response.status_code}: {response.text}"
            )
            payload = response.json()
            assert isinstance(payload, dict), (
                f"POST {path} ({scenario}) must return a JSON object"
            )
            # Array items and entries with dynamic keys can expose several JSON
            # types at one path. Only types enter the snapshot, independent of values.
            observed[path][scenario] = response_field_types(payload)
    return observed


def verify_contract(client):
    contract = normalize_contract(app.openapi())
    contract["observed_success_response_fields"] = observed_success_fields(client)
    actual = serialize(contract)
    if os.environ.get("UPDATE_OPENAPI_SNAPSHOT") == "1":
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(actual, encoding="utf-8", newline="\n")
        return

    update_hint = (
        f"For an intentional contract change, run from backend/:\n{UPDATE_COMMAND}\n"
        "In PowerShell, set $env:UPDATE_OPENAPI_SNAPSHOT = '1' before running pytest, "
        "then clear it and review the diff."
    )
    if not SNAPSHOT.is_file():
        pytest.fail(
            f"OpenAPI contract snapshot is missing.\n{update_hint}", pytrace=False
        )
    expected = serialize(json.loads(SNAPSHOT.read_text(encoding="utf-8")))
    if actual != expected:
        diff = "".join(
            unified_diff(
                expected.splitlines(keepends=True),
                actual.splitlines(keepends=True),
                fromfile="committed snapshot",
                tofile="current OpenAPI and HTTP 200 contract",
            )
        )
        pytest.fail(f"API contract changed.\n{diff}\n{update_hint}", pytrace=False)


def test_openapi_contract(contract_client):
    verify_contract(contract_client)


def test_response_types_include_container_and_mixed_array_item_types():
    assert response_field_types(
        {"items": [True, 1, 1.5, None, {"name": "example"}, []], "empty": []}
    ) == {
        "empty": "array",
        "items": "array",
        "items[]": ["array", "boolean", "null", "number", "object"],
        "items[].name": "string",
    }


@pytest.mark.parametrize(
    ("response_key", "fund_name", "removed", "added"),
    [
        pytest.param(
            "renamed_fund_names",
            FUND_NAME,
            '"fund_names": "object",',
            '"renamed_fund_names": "object",',
            id="renamed-field",
        ),
        pytest.param(
            "fund_names",
            True,
            '"fund_names.{fund_code}": "string"',
            '"fund_names.{fund_code}": "boolean"',
            id="string-to-boolean",
        ),
    ],
)
def test_fund_names_response_drift_fails_contract(
    contract_client, monkeypatch, response_key, fund_name, removed, added
):
    path = "/api/fund_names"
    route = next(
        route
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute)
        and route.path == path
        and "POST" in route.methods
    )
    original = route.dependant.call
    declared = serialize(normalize_contract(app.openapi()))

    async def change_response(**kwargs):
        payload = await original(**kwargs)
        names = payload.pop("fund_names")
        names[FUND_CODE] = fund_name
        payload[response_key] = names
        return payload

    monkeypatch.setattr(route.dependant, "call", change_response)
    monkeypatch.setattr(app, "openapi_schema", None)
    monkeypatch.delenv("UPDATE_OPENAPI_SNAPSHOT", raising=False)

    response = contract_client.post(path, json={"fund_codes": [FUND_CODE]})
    assert response.status_code == 200
    payload = response.json()
    assert payload == {response_key: {FUND_CODE: fund_name}}
    assert type(payload[response_key][FUND_CODE]) is type(fund_name)
    assert serialize(normalize_contract(app.openapi())) == declared
    with pytest.raises(pytest.fail.Exception, match="API contract changed") as error:
        verify_contract(contract_client)
    assert f"-        {removed}" in str(error.value)
    assert f"+        {added}" in str(error.value)


def test_agent_openapi_surface_and_discriminated_stream():
    paths = app.openapi()["paths"]
    agent = {
        path: set(methods)
        for path, methods in paths.items()
        if path.startswith("/api/agent/")
    }
    assert agent == {
        "/api/agent/status": {"get"},
        "/api/agent/login": {"post"},
        "/api/agent/login/{identifier}": {"get", "delete"},
        "/api/agent/chat": {"post"},
        "/api/agent/sessions/{session_id}/cancel": {"post"},
        "/api/agent/sessions/{session_id}": {"delete"},
    }
    chat = paths["/api/agent/chat"]["post"]
    assert set(chat["responses"]["200"]["content"]) == {"text/event-stream"}
    shape = chat["requestBody"]["content"]["application/json"]["schema"]
    assert set(shape["discriminator"]["mapping"]) == {"send", "recover"}
    assert (
        "202" in paths["/api/agent/sessions/{session_id}/cancel"]["post"]["responses"]
    )


def test_analysis_contract_distinguishes_candidates_and_confirmed_target(
    contract_client,
):
    request = {
        "fund_codes": [FUND_CODE],
        "fund_fees": {},
        "start_date": "2023-01-01",
        "end_date": "2024-12-31",
        "target_weights": {FUND_CODE: 1.0},
    }
    result = contract_client.post("/api/analyze", json=request).json()
    bundle = result["target_candidates"]
    assert bundle["default_candidate_id"] is None
    assert "allocation_path" in bundle and "legacy_candidates" in bundle
    for key, candidate in bundle["candidates"].items():
        assert candidate["id"] == key and candidate["risk_audit"]["status"] == "ok"
    for key, candidate in bundle["legacy_candidates"].items():
        assert candidate["id"] == key and candidate["risk_audit"]["status"] == "ok"
    fallback = contract_client.post(
        "/api/analyze", json={**request, "start_date": "2024-12-01"}
    ).json()
    assert (
        fallback["target_candidates"] is None
        and fallback["duplicate_exposure_warnings"] == []
    )
    assert fallback["fallback_target"]["weights"] == request["target_weights"]
