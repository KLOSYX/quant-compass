"""Layer C acceptance through the production React bundle and real HTTP routes."""

import re
import json
import asyncio
from threading import Event
from uuid import uuid4
import httpx
import pytest
from decimal import Decimal

from bs4 import BeautifulSoup
from playwright.sync_api import expect

from server_fixture import FUND_NAMES, HISTORY_END, ROOT


FUND_CATEGORIES = dict(zip(FUND_NAMES, ("equity", "bond", "money_market")))


@pytest.mark.parametrize("language", ["zh", "en"])
def test_cloud_provider_drawer(page, server_url, monkeypatch, language):
    """Production drawer, same-origin HTTP, and a synthetic Developer API transport."""
    from agent import service
    from agent.gemini_bridge import GeminiBridge
    from api import agent_routes

    requests = []
    release = Event()
    server_loop = None

    async def google(request):
        nonlocal server_loop
        server_loop = asyncio.get_running_loop()
        requests.append(request.method)
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.method == "POST":
            assert "synthetic question" in json.loads(request.content)["input"]
            if language == "en":
                assert await asyncio.to_thread(release.wait, 30)
        return httpx.Response(
            200,
            json={
                "id": "browser-node",
                "status": "completed",
                "created": "2026-11-30T00:00:00Z",
                "updated": "2026-11-30T00:00:00Z",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": "Synthetic Google reply"}],
                    }
                ],
            },
        )

    monkeypatch.setattr(
        service,
        "GeminiBridge",
        lambda config, **kw: GeminiBridge(
            config, transport=httpx.MockTransport(google), **kw
        ),
    )
    # Each test deployment has its own in-memory bindings and synthetic credentials.
    isolated = service.AgentService()
    monkeypatch.setattr(agent_routes, "SERVICE", isolated)
    monkeypatch.setattr(agent_routes, "LOCAL_ORIGINS", [server_url])
    for key in (
        "GEMINI_API_KEY",
        "QUANT_COMPASS_GEMINI_MODEL",
        "OPENAI_API_KEY",
        "QUANT_COMPASS_AGENT_MODEL",
    ):
        monkeypatch.setenv(key, "synthetic")
    monkeypatch.setenv("QUANT_COMPASS_AGENT_DEFAULT_PROVIDER", "gemini")
    page.set_viewport_size({"width": 420, "height": 800})
    page.add_init_script(f"localStorage.setItem('appLanguage', '{language}')")
    page.goto("/")
    page.locator("#fundCodeInput").fill("900001")
    page.locator(".agent-fab").click()
    dialog = page.get_by_role("dialog")
    provider = dialog.get_by_role("combobox").first
    expect(provider).to_have_value("gemini")
    checkbox = dialog.get_by_role("checkbox")
    checkbox.check()
    dialog.get_by_role("textbox").fill("synthetic question")
    with page.expect_request(lambda req: req.url.endswith("/api/agent/chat")) as posted:
        dialog.locator("button[type=submit]").click()
    if language == "en":
        page.wait_for_function(
            "() => !!sessionStorage.getItem('quantCompass.agent.gemini.session')"
        )
        expect(provider).to_be_disabled()
        other = page.context.new_page()
        try:
            other.goto(server_url)
            other.locator(".agent-fab").click()
            expect(other.get_by_role("checkbox")).not_to_be_checked()
            second = {
                **posted.value.post_data_json,
                "provider": "openai",
                "request_id": str(uuid4()),
            }
            rejected = other.request.post(server_url + "/api/agent/chat", data=second)
            assert (
                rejected.status == 409
                and rejected.json()["error"]["code"] == "TURN_ACTIVE"
            )
            page.reload()
            page.locator("#fundCodeInput").fill("900001")
            page.locator(".agent-fab").click()
            expect(checkbox).not_to_be_checked()
            with page.expect_request(
                lambda req: req.url.endswith("/api/agent/chat")
            ) as recovery:
                dialog.get_by_role("button", name="Recover turn").click()
            assert recovery.value.post_data_json["mode"] == "recover"
        finally:
            release.set()
            other.close()
    expect(dialog.get_by_text("Synthetic Google reply")).to_be_visible()
    provider.select_option("openai")
    expect(checkbox).not_to_be_checked()
    expect(dialog.get_by_text("Synthetic Google reply")).to_have_count(0)
    provider.select_option("gemini")
    expect(dialog.get_by_text("Synthetic Google reply")).to_be_visible()
    expect(checkbox).not_to_be_checked()
    dialog.get_by_role(
        "button", name="清空对话" if language == "zh" else "Clear conversation"
    ).click()
    expect(dialog.get_by_text("Synthetic Google reply")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(page.locator(".agent-fab")).to_be_focused()
    expect(page.locator("#fundCodeInput")).to_have_value("900001")
    assert requests == ["POST", "GET", "DELETE"]
    # Close only our fake client's transports. Its ASGI lifespan belongs to the shared fixture.
    asyncio.run_coroutine_threadsafe(isolated.close(), server_loop).result(timeout=10)


ANALYZE_BUTTON = "1. 寻找最优策略"
RECOMMEND_BUTTON = "开始分析 & 获取建议"
FEE_LABELS = {
    "zh": r"(?:总交易费用|交易总费用|交易费用合计|总费用|交易费用|交易费)",
    "en": r"(?:Total (?:Transaction )?Fees|Transaction Fees)",
}


def post_from_ui(page, endpoint, button):
    with page.expect_response(
        lambda response: (
            response.url == f"{page.url.rstrip('/')}/api/{endpoint}"
            and response.request.method == "POST"
        ),
        timeout=45_000,
    ) as pending:
        button.click()
    response = pending.value
    assert response.ok, f"{endpoint} returned {response.status}: {response.text()}"
    return response.request.post_data_json, response.json()


def asset_row(page, code):
    return page.locator(".asset-item-row").filter(
        has=page.locator(".asset-name").get_by_text(code, exact=True)
    )


def analyze(page, start="2020-01-01"):
    dates = page.locator('.backtest-pane input[type="date"]')
    dates.nth(0).fill(start)
    dates.nth(1).fill(HISTORY_END)
    _, analysis = post_from_ui(
        page, "analyze", page.get_by_role("button", name=ANALYZE_BUTTON)
    )
    expect(page.locator(".frontier-chart canvas").first).to_be_visible()
    assert len(analysis["efficient_frontier"]) > 1
    return analysis


def start_and_confirm(page):
    page.goto("/")
    expect(page.locator(".asset-item-row")).to_have_count(0)
    for code, category in FUND_CATEGORIES.items():
        page.locator("#fundCodeInput").fill(code)
        page.get_by_role("button", name="添加", exact=True).click()
        row = asset_row(page, code)
        expect(row.locator(".asset-name")).to_have_attribute("title", FUND_NAMES[code])
        row.locator("select").first.select_option(category)
        row.get_by_placeholder("0.15", exact=True).fill("0.50")
        row.get_by_placeholder("0.5", exact=True).fill("0.75")
    analysis = analyze(page)
    # The initial default candidate opens a real confirmation preview.
    # Confirmation is the same control used when choosing another candidate.
    candidates = analysis.get("target_candidates") or {}
    default_id = candidates.get("default_candidate_id")
    candidate = (candidates.get("candidates") or {}).get(default_id) or analysis[
        "efficient_frontier"
    ][analysis["recommended_point_index"]]
    expect(page.get_by_role("heading", name="目标切换预览 · 尚未生效")).to_be_visible()
    assert page.evaluate("localStorage.getItem('confirmedTarget')") is None
    page.get_by_role("button", name="确认切换目标").click()
    assert confirmed_weights(page) == candidate["weights"]
    return analysis, candidate["weights"]


def confirmed_weights(page):
    return page.evaluate("JSON.parse(localStorage.getItem('confirmedTarget')).weights")


def fill_account(page, holdings, *, cash, contribution):
    for code, amount in holdings.items():
        page.locator(f"#holding-{code}").fill(str(amount))
    fields = page.locator(".holdings-input-grid input")
    fields.nth(0).fill(str(cash))
    fields.nth(1).fill(str(contribution))


def recommend(page):
    button = page.get_by_role("button", name=RECOMMEND_BUTTON)
    submitted, result = post_from_ui(page, "current_recommendation", button)
    expect(button).to_be_enabled(timeout=45_000)
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(page.locator(".recommendation-table")).to_be_visible()
    return submitted, result


def set_limits(page, code, *, daily, monthly):
    limits = asset_row(page, code).locator('input[placeholder="不限"]')
    expect(limits).to_have_count(2)
    limits.nth(0).fill(str(daily))
    limits.nth(1).fill(str(monthly))


def money(amount):
    return f"¥{amount:.2f}"


def amount_from_text(text):
    (value,) = re.findall(r"[¥￥]\s*(-?[\d,]+\.\d{2})(?!\d)", text)
    return Decimal(value.replace(",", ""))


def plan_cells(page, asset):
    table = page.locator(".recommendation-table")
    return (
        table.get_by_role("row")
        .filter(has=page.get_by_role("cell", name=asset, exact=True))
        .get_by_role("cell")
    )


def check_projected_cash(page, result):
    expect(plan_cells(page, "现金").nth(5)).to_have_text(
        money(result["projected_cash"])
    )


def check_displayed_weights(page, weights):
    toggle = page.get_by_role(
        "button", name=re.compile(r"查看基础组合|View Base Portfolio")
    )
    if toggle.is_visible():
        toggle.click()
    table = page.locator(".details-grid table")
    for code, weight in weights.items():
        row = table.get_by_role("row").filter(has_text=FUND_NAMES[code])
        expect(row.get_by_role("cell").last).to_have_text(f"{weight:.2%}")


def visible_fee_pattern(language, amount):
    value = re.escape(f"{amount:,.2f}").replace(",", ",?")
    return re.compile(
        rf"{FEE_LABELS[language]}\s*[：:]?\s*(?:CN¥|[¥￥])\s*{value}(?!\d)", re.I
    )


def test_e1_normal_monthly_contribution(page):
    _, weights = start_and_confirm(page)
    holdings = {code: round(weights[code] * 4_000, 2) for code in FUND_NAMES}
    fill_account(page, holdings, cash=370, contribution=2_000)
    submitted, result = recommend(page)
    assert submitted["current_holdings"] == holdings
    assert submitted["weights"] == weights
    assert submitted["current_cash"] == 370
    assert submitted["monthly_budget"] == 2_000
    expect(page.get_by_text("建议买入总额", exact=True).locator("..")).to_have_text(
        re.compile(re.escape(money(result["recommended_monthly_investment"])) + r"$")
    )
    buys = [row for row in result["fund_advice"] if row["action"] == "Buy"]
    assert buys and result["transaction_fees"] > 0
    for buy in buys:
        expect(plan_cells(page, buy["name"]).nth(3)).to_have_text(money(buy["amount"]))
    check_projected_cash(page, result)
    check_displayed_weights(page, weights)
    assert visible_fee_pattern("zh", result["transaction_fees"]).search(
        page.locator(".recommendation-section").inner_text()
    ), (
        f"Monthly advice does not display API transaction_fees={money(result['transaction_fees'])}"
    )


def test_e2_purchase_limits_and_cash_reserve_shortfall(page):
    _, weights = start_and_confirm(page)
    holdings = {code: round(weights[code] * 1_000, 2) for code in FUND_NAMES}
    active = max(weights, key=weights.get)
    set_limits(page, active, daily=0, monthly=0)
    fill_account(page, holdings, cash=25, contribution=400)
    page.get_by_role("button", name="展开高级设置").click()
    reserve = page.locator("#setting-minimum_cash_reserve")
    reserve.fill("175")
    submitted, single = recommend(page)
    assert submitted["fund_investment_limits"] == {
        active: {"daily_limit": 0, "monthly_limit": 0}
    }
    assert single["cash_reserve_shortfall"] == 0
    restricted = next(row for row in single["fund_advice"] if row["code"] == active)
    assert restricted["action"] != "Buy"
    expect(plan_cells(page, restricted["name"]).last).to_contain_text(
        re.compile(r"限购|限额|额度")
    )

    for code in FUND_NAMES:
        set_limits(page, code, daily=0, monthly=0)
    reserve.fill("2000")
    submitted, result = recommend(page)
    assert set(submitted["fund_investment_limits"]) == set(FUND_NAMES)
    assert result["recommended_monthly_investment"] == 0
    assert result["cash_reserve_shortfall"] > 0
    expect(
        page.locator(".recommendation-section").get_by_text(
            f"现金储备缺口: {money(result['cash_reserve_shortfall'])}", exact=False
        )
    ).to_be_visible()
    expect(plan_cells(page, "现金").last).to_contain_text("重新计算")
    check_projected_cash(page, result)
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")


def test_e3_reanalysis_and_reload_preserve_confirmed_target(page):
    first, weights = start_and_confirm(page)
    code = next(iter(FUND_NAMES))
    fill_account(page, {code: 876}, cash=125, contribution=250)
    asset_row(page, code).get_by_placeholder("0.6", exact=True).fill("0.92")
    edited = analyze(page, start="2023-01-01")
    assert any(
        old["weights"] != new["weights"]
        for old, new in zip(first["efficient_frontier"], edited["efficient_frontier"])
    )
    new_candidate = edited["efficient_frontier"][edited["recommended_point_index"]]
    assert any(
        abs(weights[code] - value) > 1e-6
        for code, value in new_candidate["weights"].items()
    )
    assert confirmed_weights(page) == weights
    check_displayed_weights(page, weights)
    page.get_by_role("button", name="预览低波动参考点").click()
    expect(page.get_by_role("heading", name="目标切换预览 · 尚未生效")).to_be_visible()
    assert confirmed_weights(page) == weights
    page.get_by_role("button", name="取消预览，保留原目标").click()

    page.reload()
    assert confirmed_weights(page) == weights
    expect(asset_row(page, code).get_by_placeholder("0.6", exact=True)).to_have_value(
        "0.92"
    )
    # Compatible confirmed target unlocks Holdings & Budget immediately without re-running /api/analyze.
    analyze_requests = []
    page.on(
        "request",
        lambda req: analyze_requests.append(req.url)
        if req.url.endswith("/api/analyze")
        else None,
    )
    expect(page.locator(f"#holding-{code}")).to_have_value("876")
    expect(page.locator(".holdings-input-grid input").nth(0)).to_have_value("125")
    expect(page.locator(".holdings-input-grid input").nth(1)).to_have_value("250")
    check_displayed_weights(page, weights)
    submitted, _ = recommend(page)
    assert analyze_requests == []
    assert submitted["current_holdings"] == {code: 876}
    assert submitted["weights"] == confirmed_weights(page) == weights
    assert submitted["rebalance_enabled"] is True
    assert submitted["rebalance_trim_mode"] == "to_band"


def test_e5_execution_mode_toggle_contribution_only_vs_rebalance(page):
    _, weights = start_and_confirm(page)
    overweight = min(weights, key=weights.get)
    fill_account(page, {overweight: 6_000}, cash=370, contribution=240)
    # Default mode allows necessary sales with to_band trim.
    submitted_allow, result_allow = recommend(page)
    assert submitted_allow["rebalance_enabled"] is True
    assert submitted_allow["rebalance_trim_mode"] == "to_band"
    assert result_allow["rebalancing"]["policy_decision"] == "rebalance_planned"
    assert result_allow["pending_sale_proceeds"] > 0

    # Switch to contribution-only mode and verify persistence across reload.
    page.get_by_label("仅用新增资金（不主动卖出）").check()
    submitted_new, result_new = recommend(page)
    assert submitted_new["rebalance_enabled"] is False
    assert result_new["rebalancing"]["policy_decision"] == "policy_hold"
    assert result_new["pending_sale_proceeds"] == 0
    assert all(row["action"] != "Sell" for row in result_new["fund_advice"])

    page.reload()
    expect(page.get_by_label("仅用新增资金（不主动卖出）")).to_be_checked()
    submitted_reloaded, result_reloaded = recommend(page)
    assert submitted_reloaded["rebalance_enabled"] is False
    assert result_reloaded["pending_sale_proceeds"] == 0


def download_report(page, language, tmp_path):
    export_label = {"zh": "导出 HTML 投资计划", "en": "Export HTML Plan"}[language]
    with page.expect_download() as pending:
        page.get_by_role("button", name=export_label).click()
    download = pending.value
    assert (
        download.suggested_filename == "quant-compass-investment-plan-2025-12-31.html"
    )
    path = tmp_path / f"{language}-{download.suggested_filename}"
    download.save_as(path)
    return BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")


def report_rows(report, title):
    heading = report.find("h2", string=title)
    assert heading is not None, f"Missing report section {title!r}"
    table = heading.find_next_sibling("table")
    headers = [cell.get_text(strip=True) for cell in table.select("thead th")]
    rows = [
        [cell.get_text(strip=True) for cell in row.find_all("td")]
        for row in table.select("tbody tr")
    ]
    return headers, {row[0]: row[1:] for row in rows}


def assert_no_i18n_keys(text):
    keys = set()
    for rel in (
        "frontend/src/i18n/translations.js",
        "frontend/src/i18n/strategyTranslations.js",
    ):
        source = (ROOT / rel).read_text(encoding="utf-8")
        keys.update(re.findall(r"^\s+([a-z][a-z0-9_]+):", source, re.M))
    dynamic_prefixes = (
        "rebalance_",
        "risk_source_",
        "decision_",
        "asset_category_",
        "ablation_",
        "wf_",
        "candidate_",
        "stress_",
        "audit_",
    )
    visible_tokens = set(re.findall(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b", text))
    leaked = sorted(
        token
        for token in visible_tokens
        if token in keys or token.startswith(dynamic_prefixes)
    )
    assert leaked == [], f"Bare i18n keys: {leaked}"


def test_e4_bilingual_report_export(page, tmp_path):
    _, weights = start_and_confirm(page)
    overweight = min(weights, key=weights.get)
    fill_account(page, {overweight: 6_000}, cash=370, contribution=240)
    _, result = recommend(page)
    assert result["transaction_fees"] > 0
    conditional = result["rebalancing"]["conditional_buys_after_settlement"]
    assert result["pending_sale_proceeds"] > 0 and conditional
    missing = []
    for language in ("zh", "en"):
        chinese = language == "zh"
        if not chinese:
            page.locator(".language-button").click()
        expect(
            page.get_by_role(
                "heading",
                name=("智能投资建议" if chinese else "Smart Investment Advice"),
            )
        ).to_be_visible()
        assert page.evaluate("localStorage.getItem('appLanguage')") == language
        check_displayed_weights(page, weights)
        assert_no_i18n_keys(page.locator("main").inner_text())
        report = download_report(page, language, tmp_path)
        assert report.html["lang"] == ("zh-CN" if chinese else "en")
        heading = "量化罗盘投资计划" if chinese else "Quant Compass Investment Plan"
        assert report.h1.get_text() == heading == report.title.get_text()
        report_text = report.get_text(" ", strip=True)
        assert_no_i18n_keys(report_text)
        _, targets = report_rows(
            report, "选定目标配置" if chinese else "Selected Target Allocation"
        )
        _, settled_buys = report_rows(
            report,
            "到账后条件买入" if chinese else "Conditional purchases after settlement",
        )
        for code, weight in weights.items():
            assert targets[FUND_NAMES[code]] == [f"{weight:.2%}"]
        for code, amount in conditional.items():
            expect(
                page.locator(".recommendation-section").get_by_text(
                    re.compile(rf"^{FUND_NAMES[code]}: {re.escape(money(amount))} · ")
                )
            ).to_be_visible()
            assert amount_from_text(settled_buys[FUND_NAMES[code]][0]) == Decimal(
                f"{amount:.2f}"
            )

        headers, orders = report_rows(
            report, "最终定投计划" if chinese else "Final DCA Plan"
        )
        assert set(orders) == {row["name"] for row in result["fund_advice"]}
        for name, order in orders.items():
            cells = plan_cells(page, name)
            assert amount_from_text(order[1]) == amount_from_text(
                cells.nth(3).inner_text()
            )
            assert amount_from_text(order[2]) == amount_from_text(
                cells.nth(5).inner_text()
            )

        fee = visible_fee_pattern(language, result["transaction_fees"])
        if not fee.search(report_text):
            missing.append(
                f"{language} report: transaction fees {money(result['transaction_fees'])}"
            )
        weight_header = "执行后权重" if chinese else "Post-trade Weight"
        if weight_header not in headers:
            missing.append(f"{language} report: {weight_header}")
        else:
            index = headers.index(weight_header) - 1
            for row in result["fund_advice"]:
                weight = row["executable_holding"] / result["projected_total_wealth"]
                assert orders[row["name"]][index] == f"{weight:.2%}"
    assert not missing, "Required export fields missing:\n" + "\n".join(missing)


def test_agent_drawer_global_access_stale_plan_and_keyboard(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/")
    trigger = page.get_by_role("button", name="工作台助手")
    trigger.click()
    drawer = page.get_by_role("dialog", name="工作台助手")
    expect(drawer).to_be_visible()
    assert drawer.bounding_box()["width"] <= 390
    drawer.get_by_text("解释当前资产池和替代关系。").click()
    expect(drawer.get_by_role("textbox")).to_have_value("解释当前资产池和替代关系。")
    expect(drawer.get_by_role("button", name="发送")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    page.set_viewport_size({"width": 1280, "height": 900})
    _, weights = start_and_confirm(page)
    fill_account(
        page,
        {code: round(v * 4000, 2) for code, v in weights.items() if code in FUND_NAMES},
        cash=370,
        contribution=2000,
    )
    _, result = recommend(page)
    trigger.click()
    expect(drawer.get_by_text("方案已过期。", exact=False)).to_have_count(0)
    expect(drawer.get_by_role("option", name="跟随工作台 · 回测")).to_have_count(1)
    page.keyboard.press("Escape")
    page.locator(".holdings-input-grid input").nth(1).fill("4000")
    trigger.click()
    expect(drawer.get_by_text("方案已过期。", exact=False)).to_be_visible()
    assert len(result["decision_hash"]) == 64
    page.keyboard.press("Escape")
    page.get_by_role("button", name="切换语言").click()
    page.get_by_role("button", name="Workbench assistant").click()
    expect(page.get_by_text("This plan is stale.", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="Close assistant")).to_be_focused()
