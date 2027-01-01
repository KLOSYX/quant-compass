"""Tests for deterministic multi-month CSV holdings import, AI disambiguation guardrails, and routes."""

import asyncio
from unittest.mock import Mock

import pandas as pd
from fastapi.testclient import TestClient

from agent.holdings_import_ai import (
    disambiguate_ambiguous_groups,
    extract_rows_from_text,
)
from api import import_routes
from core.holdings_import import (
    match_and_aggregate_rows,
    parse_asset_ledger_csv,
    search_fund_catalog,
)
from main import app

SAMPLE_HOUSEHOLD_CSV = """资产名称,分类,渠道,家庭角色,2026年11月,2026年9月,更新日期
公积金,住房公积金,公积金,宝宝,98709.00,84784.24,2026-11-29 15:28:30
中国银行活期,现金,中国银行,宝宝,24782.90,24782.94,2026-11-29 15:28:05
小金库资产,货币基金,京东金融,宝宝,7954.90,8065.49,2026-11-29 15:27:05
易方达纳斯达克100ETF联接(QDII-,基金,京东金融,宝宝,10944.43,12753.10,2026-11-29 15:26:36
大成纳斯达克100ETF联接,基金,京东金融,宝宝,9609.08,11374.98,2026-11-29 15:24:42
广发全球精选股票(QDII)A,基金,京东金融,宝宝,18590.00,24774.97,2026-11-29 15:24:42
易方达纳斯达克100ETF联接(QDII-LOF)C,基金,支付宝,猪猪,19317.06,22509.39,2026-11-29 15:22:36
广发全球精选股票(QDII)A,基金,支付宝,猪猪,23998.44,31982.82,2026-11-29 15:22:36
博时黄金ETF联接C,黄金,支付宝,猪猪,43866.75,51689.17,2026-11-29 15:22:36
广发全球精选股票(QDII)A,基金,支付宝,家庭共享,67571.94,90053.38,2026-11-29 15:22:36
博时黄金ETF联接C,黄金,支付宝,家庭共享,130122.19,107381.72,2026-11-29 15:22:36
余额宝,现金,支付宝,家庭共享,473058.88,79316.18,2026-11-29 15:12:54
历史数据,历史数据,历史数据,家庭共享,0.00,0.00,2026-09-13 10:11:45
易方达安悦超短债债券A,基金,支付宝,家庭共享,0.00,0.00,2026-09-13 09:38:28
"""

MOCK_CATALOG = {
    "270023": "广发全球精选股票(QDII)A",
    "002611": "博时黄金ETF联接C",
    "161130": "易方达纳斯达克100ETF联接(QDII-LOF)A",
    "012870": "易方达纳斯达克100ETF联接(QDII-LOF)C",
    "000834": "大成纳斯达克100ETF联接(QDII)A",
    "019524": "大成纳斯达克100ETF联接(QDII)C",
    "006662": "易方达安悦超短债债券A",
}


def test_parse_and_aggregate_household_multimonth_csv():
    parsed = parse_asset_ledger_csv(SAMPLE_HOUSEHOLD_CSV)
    assert parsed["available_months"] == ["2026年11月", "2026年9月"]
    assert parsed["selected_month"] == "2026年11月"
    assert parsed["available_roles"] == ["宝宝", "猪猪", "家庭共享"]

    result = match_and_aggregate_rows(
        parsed["rows"],
        workbench_funds={
            "270023": "广发全球精选股票(QDII)A",
            "000300": "已有未出现基金",
        },
        catalog_funds=MOCK_CATALOG,
        current_holdings={"270023": 100000.0, "000300": 5000.0},
        current_cash=200000.0,
        target_has_risk_free=True,
    )
    by_code = {
        item["matched_code"]: item
        for item in result["grouped_items"]
        if item["matched_code"]
    }
    # 3 rows across 京东金融/支付宝 & 宝宝/猪猪/家庭共享 aggregated cleanly
    assert by_code["270023"]["total_amount"] == 110160.38
    assert by_code["270023"]["delta"] == 10160.38
    assert by_code["270023"]["in_workbench"] is True
    assert len(by_code["270023"]["source_rows"]) == 3

    # 黄金 category still recognized as gold fund and aggregated across 2 rows
    assert by_code["002611"]["total_amount"] == 173988.94
    assert by_code["002611"]["asset_category"] == "gold"
    assert by_code["002611"]["in_workbench"] is False
    assert len(by_code["002611"]["source_rows"]) == 2

    # Cash aggregates 银行活期 + 余额宝; 小金库资产 goes to RiskFree when target includes RiskFree
    assert by_code["Cash"]["total_amount"] == 497841.78
    assert by_code["RiskFree"]["total_amount"] == 7954.90

    # Truncated name & missing share-class suffix MUST be needs_review (never auto-guessed)
    review_items = [i for i in result["grouped_items"] if i["status"] == "needs_review"]
    assert len(review_items) == 2
    by_raw = {i["raw_name"]: i for i in review_items}
    assert (
        by_raw["易方达纳斯达克100ETF联接(QDII-"]["warning"]
        == "truncated_name_check_share_class"
    )
    assert {
        c["code"] for c in by_raw["易方达纳斯达克100ETF联接(QDII-"]["candidates"]
    } >= {
        "161130",
        "012870",
    }
    assert by_raw["大成纳斯达克100ETF联接"]["warning"] == "ambiguous_share_class"
    assert {c["code"] for c in by_raw["大成纳斯达克100ETF联接"]["candidates"]} >= {
        "000834",
        "019524",
    }

    # 公积金 + 历史数据 + 0.00 fund excluded by default
    excluded = [i for i in result["grouped_items"] if i["bucket"] == "exclude"]
    assert len(excluded) == 3

    # Existing non-zero holding absent from CSV is reported for anti-wipe confirmation
    assert result["unmatched_existing_holdings"] == [
        {"code": "000300", "name": "已有未出现基金", "current_amount": 5000.0}
    ]

    # Switching month column and filtering by role works deterministically
    sept = parse_asset_ledger_csv(SAMPLE_HOUSEHOLD_CSV, selected_month="2026年9月")
    assert sept["selected_month"] == "2026年9月"
    filtered = match_and_aggregate_rows(
        sept["rows"],
        workbench_funds={},
        catalog_funds=MOCK_CATALOG,
        current_holdings={},
        current_cash=0.0,
        target_has_risk_free=False,
        selected_roles=["宝宝"],
    )
    by_code_sept = {
        i["matched_code"]: i for i in filtered["grouped_items"] if i["matched_code"]
    }
    # Without target_has_risk_free, 小金库资产 merges into Cash
    assert by_code_sept["Cash"]["total_amount"] == round(24782.94 + 8065.49, 2)
    assert by_code_sept["270023"]["total_amount"] == 24774.97


def test_ai_disambiguation_strips_amounts_and_rejects_hallucinated_codes():
    parsed = parse_asset_ledger_csv(SAMPLE_HOUSEHOLD_CSV)
    matched = match_and_aggregate_rows(
        parsed["rows"],
        workbench_funds={},
        catalog_funds=MOCK_CATALOG,
        current_holdings={},
        current_cash=0.0,
    )
    seen_prompts = []

    async def fake_caller(system_prompt, user_prompt):
        seen_prompts.append(user_prompt)
        ambiguous = [
            i for i in matched["grouped_items"] if i["status"] == "needs_review"
        ]
        return {
            "suggestions": [
                {
                    "group_id": ambiguous[0]["group_id"],
                    "suggested_code": "999999",  # Hallucinated code outside candidates!
                    "suggested_bucket": "fund",
                    "suggested_category": "equity",
                    "confidence": "high",
                    "reason": "Tried to invent code",
                },
                {
                    "group_id": ambiguous[1]["group_id"],
                    "suggested_code": ambiguous[1]["candidates"][0]["code"],
                    "suggested_bucket": "fund",
                    "suggested_category": "equity",
                    "confidence": "medium",
                    "reason": "Matched from verified candidate list",
                },
            ]
        }

    suggestions, status = asyncio.run(
        disambiguate_ambiguous_groups(matched["grouped_items"], caller=fake_caller)
    )
    assert status == "applied"
    assert len(seen_prompts) == 1
    # Amounts MUST NOT be sent to cloud during CSV disambiguation
    assert "10944" not in seen_prompts[0] and "9609" not in seen_prompts[0]
    ambiguous = [i for i in matched["grouped_items"] if i["status"] == "needs_review"]
    assert suggestions[ambiguous[0]["group_id"]]["suggested_code"] is None
    assert (
        suggestions[ambiguous[1]["group_id"]]["suggested_code"]
        == ambiguous[1]["candidates"][0]["code"]
    )


def test_ai_text_extraction_and_catalog_search():
    async def fake_extract(system_prompt, user_prompt):
        return {
            "rows": [
                {
                    "raw_name": "博时黄金ETF联接C",
                    "category": "黄金",
                    "channel": "支付宝",
                    "role": "",
                    "amount": 50000,
                }
            ]
        }

    rows, status = asyncio.run(
        extract_rows_from_text("支付宝 博时黄金ETF联接C 50000元", caller=fake_extract)
    )
    assert status == "applied" and len(rows) == 1
    assert rows[0]["amount"] == 50000.0

    hits = search_fund_catalog(
        "黄金", workbench_funds={}, catalog_funds=MOCK_CATALOG, limit=5
    )
    assert hits and hits[0]["code"] == "002611"


def test_holdings_import_http_routes_and_origin_guard(monkeypatch):
    mock_df = pd.DataFrame(
        [{"基金代码": k, "基金简称": v} for k, v in MOCK_CATALOG.items()]
    ).set_index("基金代码")
    monkeypatch.setattr(
        import_routes.core_data, "_get_fund_list", Mock(return_value=mock_df)
    )

    with TestClient(app) as client:
        # Cross-origin blocked
        bad = client.post(
            "/api/holdings/parse_import",
            json={"input_mode": "csv", "content": SAMPLE_HOUSEHOLD_CSV},
            headers={"origin": "https://evil.example"},
        )
        assert bad.status_code == 403

        # Valid CSV import works completely offline without AI
        resp = client.post(
            "/api/holdings/parse_import",
            json={
                "input_mode": "csv",
                "content": SAMPLE_HOUSEHOLD_CSV,
                "workbench_funds": {"270023": "广发全球精选股票(QDII)A"},
                "current_holdings": {"270023": 100000.0},
                "current_cash": 100000.0,
                "target_has_risk_free": True,
                "use_ai": False,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ai_status"] == "not_requested"
        assert data["catalog_available"] is True
        assert data["summary"]["needs_review_count"] == 2

        # Unstructured free text without AI consent returns 422
        unstructured = client.post(
            "/api/holdings/parse_import",
            json={
                "input_mode": "text",
                "content": "我支付宝里有博时黄金5万元",
                "use_ai": False,
            },
        )
        assert unstructured.status_code == 422

        # Catalog search endpoint returns verified matches with no-store header
        search = client.get("/api/holdings/search_funds", params={"q": "002611"})
        assert search.status_code == 200
        assert search.headers.get("cache-control") == "no-store"
        assert search.json()["items"][0]["code"] == "002611"
        assert resp.headers.get("cache-control") == "no-store"

        # Non-JSON content type rejected before parsing
        bad_ct = client.post(
            "/api/holdings/parse_import",
            content="raw text",
            headers={"content-type": "text/plain"},
        )
        assert bad_ct.status_code == 415

        # NaN JSON rejected before Pydantic
        nan_body = client.post(
            "/api/holdings/parse_import",
            content='{"input_mode":"csv","content":"a,2026年11月\\nx,1","current_cash":NaN}',
            headers={"content-type": "application/json"},
        )
        assert nan_body.status_code == 400


def test_csv_trailing_commas_english_headers_money_market_and_placeholder_workbench():
    csv_edge = (
        "Asset Category,Asset Name,2026年11月\n"
        "基金,广发全球精选股票(QDII)A,12000.00,trailing_extra\n"
        "基金,南方天天利货币B,5000.00\n"
        "基金,易方达现金增利货币A,3000.00\n"
    )
    parsed = parse_asset_ledger_csv(csv_edge)
    assert len(parsed["rows"]) == 3
    matched = match_and_aggregate_rows(
        parsed["rows"],
        # Placeholder name equal to code must NOT overwrite official catalog name
        workbench_funds={"270023": "270023"},
        catalog_funds=MOCK_CATALOG,
        current_holdings={},
        current_cash=0.0,
        target_has_risk_free=True,
    )
    by_code = {
        i["matched_code"]: i for i in matched["grouped_items"] if i["matched_code"]
    }
    assert by_code["270023"]["total_amount"] == 12000.0
    assert by_code["270023"]["in_workbench"] is True
    assert by_code["RiskFree"]["total_amount"] == 8000.0

    # Offline catalog with single A-class fund in workbench must still flag missing share class
    offline = match_and_aggregate_rows(
        [
            {
                "row_id": "r1",
                "raw_name": "大成纳斯达克100ETF联接",
                "category": "基金",
                "channel": "",
                "role": "",
                "amount": 5000.0,
                "updated_at": "",
            }
        ],
        workbench_funds={"000834": "大成纳斯达克100ETF联接(QDII)A"},
        catalog_funds={},
        current_holdings={},
        current_cash=0.0,
    )
    assert offline["grouped_items"][0]["status"] == "needs_review"
    assert offline["grouped_items"][0]["warning"] == "ambiguous_share_class"


def test_ask_json_real_paths_for_gemini_and_openai_and_rejects_booleans_and_nan(
    monkeypatch,
):
    from types import SimpleNamespace
    from agent import holdings_import_ai
    from agent.holdings_import_ai import AgentConfig

    class FakeGenaiClient:
        def __init__(self, **kwargs):
            self.aio = SimpleNamespace(
                models=SimpleNamespace(generate_content=self._gen),
                aclose=self._aclose,
            )

        async def _gen(self, **kwargs):
            return SimpleNamespace(
                text='{"rows":[{"raw_name":"博时黄金ETF联接C","amount":5000},{"raw_name":"bad_bool","amount":true}]}'
            )

        async def _aclose(self):
            return None

        def close(self):
            return None

    class FakeOpenAIClient:
        def __init__(self):
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=self._create)
            )

        async def _create(self, **kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='{"rows":[{"raw_name":"广发全球精选股票(QDII)A","amount":8888}]}'
                        )
                    )
                ]
            )

        async def close(self):
            return None

    monkeypatch.setattr(holdings_import_ai.genai, "Client", FakeGenaiClient)
    monkeypatch.setattr(
        AgentConfig,
        "from_environment",
        classmethod(lambda cls, provider="gemini": AgentConfig(model="m", api_key="k")),
    )
    monkeypatch.setattr(AgentConfig, "client", lambda self: FakeOpenAIClient())

    gm_rows, gm_status = asyncio.run(
        extract_rows_from_text("some text", provider="gemini")
    )
    assert gm_status == "applied"
    assert len(gm_rows) == 1 and gm_rows[0]["raw_name"] == "博时黄金ETF联接C"

    oa_rows, oa_status = asyncio.run(
        extract_rows_from_text("some text", provider="openai")
    )
    assert oa_status == "applied"
    assert len(oa_rows) == 1 and oa_rows[0]["amount"] == 8888.0

    # Non-finite JSON constant in AI reply falls back cleanly
    async def bad_nan_caller(s, u):
        return holdings_import_ai._parse_json_payload(
            '{"rows":[{"raw_name":"X","amount":NaN}]}'
        )

    nan_rows, nan_status = asyncio.run(
        extract_rows_from_text("x", caller=bad_nan_caller)
    )
    assert nan_rows == [] and nan_status == "failed_fallback"
