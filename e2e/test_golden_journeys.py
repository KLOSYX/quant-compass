"""Layer C acceptance through the production React bundle and real HTTP routes."""

import re
import asyncio
from threading import Event
from uuid import uuid4
import pytest
from decimal import Decimal

from bs4 import BeautifulSoup
from playwright.sync_api import expect

from server_fixture import FUND_NAMES, HISTORY_END, ROOT


FUND_CATEGORIES = dict(zip(FUND_NAMES, ("equity", "bond", "money_market")))


async def offline_models(self):
    self.rows = [
        dict(
            model="fixture-alpha",
            label="Alpha with a deliberately long model name for narrow screens",
            efforts=["low", "medium"],
            default_effort="low",
            is_default=True,
        ),
        dict(
            model="fixture-beta",
            label="Beta",
            efforts=["medium", "high"],
            default_effort="medium",
            is_default=False,
        ),
    ]
    return self.rows


@pytest.mark.parametrize("language", ["zh", "en"])
def test_codex_drawer(page, server_url, monkeypatch, language):
    """Production drawer, same-origin HTTP, and local Agent runtime with synthetic adapter."""
    from agent import service
    from api import agent_routes

    seen_messages = []
    release = Event()
    server_loop = None

    async def synthetic(self, turn, message):
        nonlocal server_loop
        server_loop = asyncio.get_running_loop()
        assert "synthetic question" in message
        assert (turn.model, turn.effort) == ("fixture-beta", "high")
        seen_messages.append("codex")
        if language == "en":
            assert await asyncio.to_thread(release.wait, 30)
        turn.publish_text(0, 0, "Synthetic Codex reply", replace=False)

    monkeypatch.setattr(service.CodexClient, "run", synthetic)

    def ready():
        return dict(enabled=True, configured=True)

    monkeypatch.setattr(service, "status", ready)
    monkeypatch.setattr(agent_routes.ModelCatalog, "load", offline_models)
    monkeypatch.setattr(agent_routes, "codex_status", ready)
    isolated = service.AgentService()
    monkeypatch.setattr(agent_routes, "SERVICE", isolated)
    monkeypatch.setattr(agent_routes, "LOCAL_ORIGINS", [server_url])
    page.set_viewport_size({"width": 420, "height": 800})
    page.add_init_script(f"localStorage.setItem('appLanguage', '{language}')")
    page.goto("/")
    page.get_by_role(
        "button",
        name="开始设置长期目标" if language == "zh" else "Set up my long-term goal",
    ).click()
    page.locator("#fundCodeInput").fill("900001")
    page.locator(".agent-fab").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("checkbox").check()
    picker = dialog.locator(".codex-model-picker select")
    send = dialog.locator("button[type=submit]")
    page.set_viewport_size({"width": 320, "height": 800})
    for control in (picker.first, picker.last):
        expect(control).to_be_visible()
        assert abs(control.bounding_box()["y"] - send.bounding_box()["y"]) < 8
    page.set_viewport_size({"width": 420, "height": 800})
    for menu in (
        dialog.locator(".agent-context-pill select"),
        picker.first,
        picker.last,
    ):
        menu.click()
        page.keyboard.press("Escape")
        expect(dialog).to_be_visible()
    picker.first.select_option("fixture-beta")
    expect(picker.last).to_have_value("medium")
    picker.last.select_option("high")
    assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth")
    dialog.get_by_role("textbox").fill("synthetic question")
    with page.expect_request(lambda req: req.url.endswith("/api/agent/chat")) as posted:
        dialog.locator("button[type=submit]").click()
    if language == "en":
        page.wait_for_function(
            "() => !!sessionStorage.getItem('quantCompass.agent.codex.session')"
        )
        other = page.context.new_page()
        try:
            other.goto(server_url)
            other.locator(".agent-fab").click()
            second = {
                **posted.value.post_data_json,
                "request_id": str(uuid4()),
            }
            rejected = other.request.post(server_url + "/api/agent/chat", data=second)
            assert (
                rejected.status == 409
                and rejected.json()["error"]["code"] == "TURN_ACTIVE"
            )
            page.reload()
            page.get_by_role(
                "button",
                name="开始设置长期目标"
                if language == "zh"
                else "Set up my long-term goal",
            ).click()
            page.locator("#fundCodeInput").fill("900001")
            page.locator(".agent-fab").click()
            with page.expect_request(
                lambda req: req.url.endswith("/api/agent/chat")
            ) as recovery:
                dialog.get_by_role("button", name="Recover turn").click()
            assert recovery.value.post_data_json["mode"] == "recover"
        finally:
            release.set()
            other.close()
    expect(dialog.get_by_text("Synthetic Codex reply")).to_be_visible()
    dialog.get_by_role(
        "button", name="清空对话" if language == "zh" else "Clear conversation"
    ).click()
    expect(dialog.get_by_text("Synthetic Codex reply")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(page.locator(".agent-fab")).to_be_focused()
    expect(page.locator("#fundCodeInput")).to_have_value("900001")
    assert seen_messages == ["codex"]
    asyncio.run_coroutine_threadsafe(isolated.close(), server_loop).result(timeout=10)


ANALYZE_BUTTON = "下一步：核对历史数据"
RECOMMEND_BUTTON = "生成本月操作清单"
FEE_LABELS = {
    "zh": r"(?:预计交易费用|总交易费用|交易总费用|交易费用合计|总费用|交易费用|交易费)",
    "en": r"(?:Estimated fees|Total (?:Transaction )?Fees|Transaction Fees)",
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
    return page.locator(".fund-light-card").filter(
        has=page.locator(".asset-code").get_by_text(code, exact=True)
    )


def open_fund_settings(row):
    drawer = row.locator(".fund-card-drawer")
    if drawer.count() == 0:
        row.locator(".fund-settings-btn").click()
    return drawer


def go_home(page):
    page.locator(".brand-home-btn").click()


def open_goal_step1(page):
    if page.locator("#fundCodeInput").is_visible():
        return
    step1 = page.get_by_role("button", name="1. 管理我的基金池")
    if step1.is_visible():
        step1.click()
        return
    go_home(page)
    setup_btn = page.get_by_role("button", name="开始设置长期目标")
    if setup_btn.is_visible():
        setup_btn.click()
    else:
        page.get_by_role("button", name="管理目标与基金池").click()


def open_monthly_step1(page):
    if page.locator("#workbench-current-cash").is_visible():
        return
    next_monthly = page.get_by_role("button", name="目标已就绪，去开始本月定投")
    if next_monthly.is_visible():
        next_monthly.click()
        return
    step1 = page.get_by_role("button", name="1. 资金与底线")
    if step1.is_visible():
        step1.click()
        return
    go_home(page)
    page.get_by_role("button", name="进入本月定投").click()


def analyze(page, start="2020-01-01"):
    open_goal_step1(page)
    date_drawer = page.locator(".date-range-drawer")
    if not date_drawer.evaluate("el => el.open"):
        date_drawer.locator("summary").click()
    dates = date_drawer.locator('input[type="date"]')
    dates.nth(0).fill(start)
    dates.nth(1).fill(HISTORY_END)
    _, check = post_from_ui(
        page, "check_history", page.get_by_role("button", name=ANALYZE_BUTTON)
    )
    window = check["history_window"]
    review = page.get_by_role("region", name="测算前核对历史数据")
    expect(review).to_contain_text(window["actual_start_date"])
    expect(review).to_contain_text(f"{window['common_months']} 个月")
    _, analysis = post_from_ui(page, "analyze", page.get_by_test_id("confirm-history"))
    expect(page.locator("#step-frontier")).to_be_visible()
    assert len(analysis["efficient_frontier"]) > 1
    return analysis


def start_and_confirm(page):
    page.goto("/")
    open_goal_step1(page)
    expect(page.locator(".fund-light-card")).to_have_count(0)
    for code, category in FUND_CATEGORIES.items():
        page.locator("#fundCodeInput").fill(code)
        page.get_by_role("button", name="添加", exact=True).click()
        row = asset_row(page, code)
        expect(row.locator(".fund-card-name-row strong")).to_have_attribute(
            "title", FUND_NAMES[code]
        )
        row.locator(".fund-category-select").select_option(category)
        drawer = open_fund_settings(row)
        drawer.get_by_placeholder("0.15", exact=True).fill("0.50")
        drawer.get_by_placeholder("0.5", exact=True).fill("0.75")
    analysis = analyze(page)
    candidates = analysis.get("target_candidates") or {}
    assert candidates.get("default_candidate_id") is None
    expect(page.get_by_role("heading", name="目标切换预览 · 尚未生效")).to_have_count(0)
    assert_no_i18n_keys(page.locator("#step-frontier").inner_text())
    primary_ids = candidates.get("primary_candidate_ids") or []
    chosen_id = "path_balanced" if "path_balanced" in primary_ids else primary_ids[0]
    candidate = candidates["candidates"][chosen_id]
    card = page.get_by_test_id(f"goal-card-{chosen_id}")
    expect(card).to_be_visible()
    card.get_by_role("button", name="预览并选用此方案").click()
    expect(page.get_by_role("heading", name="目标切换预览 · 尚未生效")).to_be_visible()
    assert page.evaluate("localStorage.getItem('confirmedTarget')") is None
    page.get_by_role("button", name="确认切换目标").click()
    assert confirmed_weights(page) == candidate["weights"]
    return analysis, candidate["weights"]


def confirmed_weights(page):
    return page.evaluate("JSON.parse(localStorage.getItem('confirmedTarget')).weights")


def fill_account(page, holdings, *, cash, contribution, reserve=None):
    open_monthly_step1(page)
    confirm = page.get_by_role("checkbox", name=re.compile("已核对本期结转"))
    confirm.check()
    expect(confirm).to_be_checked()
    page.locator("#workbench-current-cash").fill(str(cash))
    page.locator("#workbench-monthly-budget").fill(str(contribution))
    if reserve is not None:
        page.locator("#setting-minimum_cash_reserve").fill(str(reserve))
    page.get_by_role("button", name="下一步：核对持仓").click()
    other_drawer = page.locator("#step-holdings details.workbench-drawer")
    for code, amount in holdings.items():
        field = page.locator(f"#holding-{code}")
        if not field.is_visible() and other_drawer.count() > 0:
            if not other_drawer.first.evaluate("el => el.open"):
                other_drawer.first.locator("summary").click()
        field.fill(str(amount))


def recommend(page):
    stale_btn = page.get_by_role("button", name="立即重新计算")
    if stale_btn.is_visible():
        button = stale_btn
    else:
        if not page.get_by_role("button", name=RECOMMEND_BUTTON).is_visible():
            page.get_by_role("button", name="2. 核对持仓").click()
        button = page.get_by_role("button", name=RECOMMEND_BUTTON)
    submitted, result = post_from_ui(page, "current_recommendation", button)
    expect(page.locator(".recommendation-section")).to_be_visible(timeout=45_000)
    expect(page.get_by_role("alert")).to_have_count(0)
    recon = page.get_by_test_id("reconciliation-drawer")
    if not recon.evaluate("el => el.open"):
        recon.locator("summary").click()
    expect(page.locator(".recommendation-table")).to_be_visible()
    return submitted, result


def set_limits(page, code, *, daily, monthly):
    open_goal_step1(page)
    drawer = open_fund_settings(asset_row(page, code))
    limits = drawer.locator('input[placeholder="不限"]')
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
    assert confirmed_weights(page) == weights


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
    expect(page.locator(".kpi-card.kpi-primary .kpi-value")).to_have_text(
        money(result["recommended_monthly_investment"])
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
    fill_account(page, holdings, cash=25, contribution=400, reserve=175)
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
    open_monthly_step1(page)
    page.locator("#setting-minimum_cash_reserve").fill("2000")
    page.get_by_role("button", name="下一步：核对持仓").click()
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


def test_reselect_growth_after_history_change(page):
    start_and_confirm(page)
    card = page.get_by_test_id("goal-card-path_growth")
    select = card.get_by_role("button", name="预览并选用此方案")
    confirm = page.get_by_role("button", name="确认切换目标")
    select.click()
    confirm.click()

    def saved():
        return page.evaluate("JSON.parse(localStorage.getItem('confirmedTarget'))")

    original = saved()
    updated = analyze(page, start="2023-01-01")["target_candidates"]["candidates"][
        "path_growth"
    ]
    assert original["weights"] == updated["weights"]
    assert original["window_start"] != updated["window_start"]
    select.click()
    expect(page.locator(".target-change-preview")).to_contain_text(
        updated["window_start"]
    )
    assert saved() == original
    confirm.click()
    assert saved()["window_start"] == updated["window_start"]
    expect(card.get_by_role("button", name="当前正在使用")).to_be_disabled()
    page.get_by_role("button", name="撤销最近一次目标切换").click()
    confirm.click()
    assert saved()["risk_audit"] == original["risk_audit"]
    assert saved()["window_start"] == original["window_start"]


def test_monthly_cash_survives_reload(page):
    start_and_confirm(page)
    open_monthly_step1(page)
    page.locator("#workbench-current-cash").fill("100000")
    toggle = page.locator('[aria-controls="advanced-settings"]')
    toggle.click()
    amount = page.locator("#available-cash")
    amount.fill("80000")
    page.reload()
    open_monthly_step1(page)
    toggle.click()
    expect(amount).to_have_value("80000")
    expect(
        page.get_by_role("checkbox", name=re.compile("已核对本期结转"))
    ).not_to_be_checked()
    fill_account(page, {}, cash=100000, contribution=1000)
    submitted, _ = recommend(page)
    assert submitted["available_existing_cash"] == 80000
    assert submitted["current_cash"] == 100000


def test_e3_reanalysis_and_reload_preserve_confirmed_target(page):
    first, weights = start_and_confirm(page)
    code = next(iter(FUND_NAMES))
    fill_account(page, {code: 876}, cash=125, contribution=250)
    open_goal_step1(page)
    open_fund_settings(asset_row(page, code)).get_by_placeholder(
        "0.6", exact=True
    ).fill("0.92")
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
    pro_view = page.get_by_test_id("goal-pro-view")
    pro_view.locator("summary").first.click()
    page.get_by_role("button", name="预览低波动参考点").click()
    expect(page.get_by_role("heading", name="目标切换预览 · 尚未生效")).to_be_visible()
    assert confirmed_weights(page) == weights
    page.get_by_role("button", name="取消预览，保留原目标").click()

    page.reload()
    assert confirmed_weights(page) == weights
    open_goal_step1(page)
    expect(
        open_fund_settings(asset_row(page, code)).get_by_placeholder("0.6", exact=True)
    ).to_have_value("0.92")
    # Compatible confirmed target unlocks Monthly Wizard immediately without re-running /api/analyze.
    analyze_requests = []
    page.on(
        "request",
        lambda req: analyze_requests.append(req.url)
        if req.url.endswith("/api/analyze")
        else None,
    )
    open_monthly_step1(page)
    expect(page.locator("#workbench-current-cash")).to_have_value("125")
    expect(page.locator("#workbench-monthly-budget")).to_have_value("250")
    page.get_by_role("button", name="下一步：核对持仓").click()
    expect(page.locator(f"#holding-{code}")).to_have_value("876")
    submitted, _ = recommend(page)
    assert analyze_requests == []
    assert submitted["current_holdings"] == {code: 876}
    assert submitted["weights"] == confirmed_weights(page) == weights
    assert submitted["rebalance_enabled"] is True
    assert submitted["rebalance_trim_mode"] == "to_band"


def test_e5_execution_mode_toggle_contribution_only_vs_rebalance(page):
    _, weights = start_and_confirm(page)
    overweight = "990001"
    fill_account(page, {overweight: 6_000}, cash=370, contribution=240)
    submitted_allow, result_allow = recommend(page)
    assert "authorizeNext" not in submitted_allow
    assert "authorize_settled_next_period" not in submitted_allow
    assert submitted_allow["carry_confirmed"] is True
    assert submitted_allow["rebalance_enabled"] is True
    assert submitted_allow["rebalance_trim_mode"] == "to_band"
    assert result_allow["rebalancing"]["policy_decision"] == "rebalance_planned"
    assert result_allow["pending_sale_proceeds"] > 0

    open_monthly_step1(page)
    page.get_by_role("radio", name=re.compile(r"仅用新增资金")).check()
    expect(
        page.get_by_role("checkbox", name=re.compile("已核对本期结转"))
    ).to_be_visible()
    page.get_by_role("button", name="下一步：核对持仓").click()
    submitted_new, result_new = recommend(page)
    assert submitted_new["rebalance_enabled"] is False
    assert result_new["rebalancing"]["policy_decision"] == "policy_hold"
    assert result_new["pending_sale_proceeds"] == 0
    assert all(row["action"] != "Sell" for row in result_new["fund_advice"])

    page.reload()
    open_monthly_step1(page)
    expect(page.get_by_role("radio", name=re.compile(r"仅用新增资金"))).to_be_checked()
    page.get_by_role("button", name="下一步：核对持仓").click()
    submitted_reloaded, result_reloaded = recommend(page)
    assert submitted_reloaded["carry_confirmed"] is False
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
        "frontend/src/i18n/ledgerTranslations.js",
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
        "history_",
        "pool_note_",
        "legacy_limit_",
    )
    visible_tokens = set(re.findall(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b", text))
    leaked = sorted(
        token
        for token in visible_tokens
        if token in keys or token.startswith(dynamic_prefixes)
    )
    assert leaked == [], f"Bare i18n keys: {leaked}"
    agent_leaked = sorted(set(re.findall(r"\bagent_[a-z0-9_]+\b", text)))
    assert agent_leaked == [], f"Bare agent i18n keys: {agent_leaked}"


def test_e4_bilingual_report_export(page, tmp_path):
    _, weights = start_and_confirm(page)
    overweight = "990001"
    fill_account(page, {overweight: 6_000}, cash=370, contribution=240)
    _, result = recommend(page)
    assert result["transaction_fees"] > 0
    conditional = result["rebalancing"]["conditional_buys_after_settlement"]
    assert result["pending_sale_proceeds"] > 0 and not conditional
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
        assert (
            "卖款本期不用" if chinese else "No sale proceeds are spendable"
        ) in report_text
        assert ("风险减仓" if chinese else "Risk reduction") in report_text
        assert (
            "到账后条件买入" if chinese else "Conditional purchases after settlement"
        ) not in report_text
        expect(page.locator(".action-check-card.is-conditional")).to_have_count(0)
        for code, weight in weights.items():
            assert targets[FUND_NAMES[code]] == [f"{weight:.2%}"]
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
    drawer.get_by_text("用白话解释一下我基金池里这些基金分别起什么作用？").click()
    expect(drawer.get_by_role("textbox")).to_have_value(
        "用白话解释一下我基金池里这些基金分别起什么作用？"
    )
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
    expect(drawer.get_by_role("option", name="跟随工作台 · 本月建议")).to_have_count(1)
    page.keyboard.press("Escape")
    open_monthly_step1(page)
    page.locator("#workbench-monthly-budget").fill("4000")
    trigger.click()
    expect(drawer.get_by_text("方案已过期。", exact=False)).to_be_visible()
    assert len(result["decision_hash"]) == 64
    page.keyboard.press("Escape")
    page.get_by_role("button", name="切换语言").click()
    page.get_by_role("button", name="Workbench assistant").click()
    expect(page.get_by_text("This plan is stale.", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="Close assistant")).to_be_focused()

    # Verify warm-white theme, wide toggle, and Codex setup instructions.
    agent_dialog = page.locator("#workbench-agent")
    bg = agent_dialog.evaluate("el => getComputedStyle(el).backgroundColor")
    assert bg == "rgb(247, 246, 242)"
    drawer_box_std = agent_dialog.bounding_box()["width"]
    agent_dialog.get_by_role("button", name="Wide view").click()
    page.wait_for_timeout(250)
    drawer_box_wide = agent_dialog.bounding_box()["width"]
    assert drawer_box_wide > drawer_box_std + 100
    agent_dialog.get_by_role("button", name="Standard view").click()
    agent_dialog.get_by_role("button", name="Settings", exact=True).click()
    expect(agent_dialog.get_by_text("Set up local Codex")).to_be_visible()
    assert_no_i18n_keys(agent_dialog.inner_text())
    page.keyboard.press("Escape")


def test_e6_history_window_warning_and_proxy_backfill(
    page, server_url, monkeypatch, tmp_path
):
    import sqlite3
    import numpy as np
    import pandas as pd
    from core import data, offline_etf
    from core.domain import ReturnQuality
    from server_fixture import offline_navs

    assert server_url
    base_navs = offline_navs()
    parent_series = base_navs["990001"].copy() * 1.0005
    # Newly-established QDII feeder starting 2024-05-21 (< 24 months before 2025-12-31).
    feeder_dates = parent_series.index[
        parent_series.index >= pd.Timestamp("2024-05-21")
    ]
    feeder_series = (
        parent_series.loc[feeder_dates] / parent_series.loc[feeder_dates[0]]
    ).rename("990004")

    # Offline catalog ETF 159999.SZ with distorted secondary-market price (tests auto fallback to etf_nav).
    etf_db = tmp_path / "offline_etf.sqlite3"
    rng = np.random.default_rng(7)
    distorted_px = parent_series.values * (
        1.0
        + 0.15 * np.sin(np.arange(len(parent_series)) / 5.0)
        + rng.normal(0, 0.04, len(parent_series))
    )
    with sqlite3.connect(etf_db) as conn:
        conn.execute(
            "create table prices(code text not null, date text not null, open real, high real, low real, close real, volume real, amount real, upper_limit real, lower_limit real, previous_close real, vendor_factor real)"
        )
        conn.execute(
            "create table mapping(代码 text primary key, 名称 text, 上市日期 text, 退市日期 text, 更新时间 text)"
        )
        conn.execute("create table metadata(payload text not null)")
        conn.execute(
            "insert into mapping values(?,?,?,?,?)",
            (
                "159999.SZ",
                "离线亚太精选ETF(QDII)",
                "2020-01-02",
                "2200-01-01",
                "2025-12-31",
            ),
        )
        rows = [
            (
                "159999.SZ",
                dt.strftime("%Y-%m-%d"),
                float(px),
                float(px),
                float(px),
                float(px),
                1000.0,
                1000.0,
                float(px) * 1.1,
                float(px) * 0.9,
                float(px),
                1.0,
            )
            for dt, px in zip(parent_series.index, distorted_px, strict=True)
        ]
        conn.executemany("insert into prices values(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute(
            "insert into metadata values(?)",
            (
                '{"first_price_date":"2016-12-01","latest_price_date":"2025-12-31","codes":1,"mapping_codes":1}',
            ),
        )

    monkeypatch.setenv("QUANT_COMPASS_ETF_DB_PATH", str(etf_db))
    offline_etf._catalog.cache_clear()
    offline_etf._metadata.cache_clear()

    extended_names = {
        **FUND_NAMES,
        "990004": "离线亚太精选ETF联接(QDII)A",
        "159999": "离线亚太精选ETF(QDII)",
    }
    extended_list = pd.DataFrame(
        {
            "基金简称": list(extended_names.values()),
            "基金类型": ["股票型", "债券型", "货币型", "指数型-海外股票", "ETF"],
        },
        index=pd.Index(extended_names, name="基金代码"),
    )
    all_navs = {
        **base_navs,
        "990004": feeder_series,
        "159999": parent_series.rename("159999"),
    }

    def patched_nav(code, _fund_type):
        nav = all_navs[code].copy()
        nav.attrs["return_quality"] = ReturnQuality(
            status="verified",
            corporate_action_coverage_complete=True,
            reconciliation_tolerance=0.0,
            availability_quality="observed",
        )
        nav.attrs["total_return_reconciled"] = True
        nav.attrs["corporate_actions"] = ()
        return nav

    monkeypatch.setattr(data, "_get_fund_list", lambda: extended_list)
    monkeypatch.setattr(data, "_get_fund_nav", patched_nav)

    try:
        page.goto("/")
        open_goal_step1(page)
        categories = {**FUND_CATEGORIES, "990004": "equity"}
        for code, category in categories.items():
            page.locator("#fundCodeInput").fill(code)
            page.get_by_role("button", name="添加", exact=True).click()
            row = asset_row(page, code)
            expect(row.locator(".fund-card-name-row strong")).to_have_attribute(
                "title", extended_names[code]
            )
            row.locator(".fund-category-select").select_option(category)

        # Pre-check intercepts short-history fund BEFORE running /api/analyze
        date_drawer = page.locator(".date-range-drawer")
        if not date_drawer.evaluate("el => el.open"):
            date_drawer.locator("summary").click()
        dates = date_drawer.locator('input[type="date"]')
        dates.nth(0).fill("2020-01-01")
        dates.nth(1).fill(HISTORY_END)
        with page.expect_response(
            lambda resp: resp.url == f"{server_url}/api/check_history"
            and resp.request.method == "POST",
            timeout=45_000,
        ) as precheck:
            page.get_by_role("button", name=ANALYZE_BUTTON).click()
        assert precheck.value.ok
        precheck_card = page.locator(".proxy-batch-card")
        expect(precheck_card).to_be_visible()
        expect(precheck_card).to_contain_text("990004")
        expect(precheck_card).to_contain_text("159999.SZ")

        # User can skip backfill once to inspect raw short-window analysis
        _, initial = post_from_ui(
            page,
            "analyze",
            page.get_by_role("button", name="暂不补齐，直接按现有历史测算"),
        )
        assert initial["history_window"]["is_truncated"] is True
        assert initial["history_window"]["common_months"] < 24

        quick_banner = page.locator(".proxy-quick-banner")
        expect(quick_banner).to_be_visible()

        pro_view = page.get_by_test_id("goal-pro-view")
        pro_view.locator("summary").first.click()
        banner = page.locator("#step-frontier").get_by_role(
            "region", name="共同历史窗口"
        )
        expect(banner).to_be_visible()
        expect(banner).to_contain_text("990004")
        expect(banner).to_contain_text("2024-05-21")
        expect(banner).to_contain_text("保留纯真实净值短窗")

        with page.expect_response(
            lambda resp: resp.url == f"{server_url}/api/analyze"
            and resp.request.method == "POST",
            timeout=45_000,
        ) as rebound:
            quick_banner.get_by_role(
                "button", name=re.compile(r"应用已选代理（1 只）并重新测算")
            ).click()
        assert rebound.value.ok
        rebound_json = rebound.value.json()
        assert rebound_json["history_window"]["has_proxied_history"] is True
        assert rebound_json["history_window"]["common_months"] > 60
        assert (
            page.evaluate(
                "JSON.parse(localStorage.getItem('fundHistoryProxies'))['990004'].proxy_code"
            )
            == "159999.SZ"
        )
        # Once bound, the quick prompt does not keep looping
        expect(page.locator(".proxy-quick-banner")).to_have_count(0)

        pro_view.locator("summary").first.click()
        expect(banner).to_contain_text("已回填")
        expect(banner).to_contain_text("母 ETF 官方净值")
        assert_no_i18n_keys(page.locator("#step-frontier").inner_text())

        rebound_cands = rebound_json.get("target_candidates") or {}
        assert rebound_cands.get("default_candidate_id") is None
        expect(
            page.get_by_role("heading", name="目标切换预览 · 尚未生效")
        ).to_have_count(0)
        rebound_ids = rebound_cands.get("primary_candidate_ids") or []
        chosen_id = (
            "path_balanced" if "path_balanced" in rebound_ids else rebound_ids[0]
        )
        page.get_by_test_id(f"goal-card-{chosen_id}").get_by_role(
            "button", name="预览并选用此方案"
        ).click()
        page.get_by_role("button", name="确认切换目标").click()
        holdings = {code: 1000 for code in categories}
        fill_account(page, holdings, cash=300, contribution=2000)
        submitted_rec, _ = recommend(page)
        assert submitted_rec.get("history_proxies", {}) == {}

        # Backtest now runs on demand in ResearchHub with a single history window banner.
        page.get_by_role("button", name="历史回测与研究").click()
        with page.expect_response(
            lambda resp: resp.url == f"{server_url}/api/backtest_strategies"
            and resp.request.method == "POST"
            and resp.request.post_data_json.get("include_walk_forward") is True,
            timeout=45_000,
        ) as bt_resp:
            page.get_by_role("button", name="开始历史模拟回测").click()
        assert bt_resp.value.ok
        assert (
            bt_resp.value.request.post_data_json["history_proxies"]["990004"][
                "proxy_code"
            ]
            == "159999.SZ"
        )

        expect(page.locator(".history-window")).to_have_count(1, timeout=15_000)
        bt_banner = page.locator(".history-window").first
        expect(bt_banner).to_be_visible()
        expect(bt_banner).to_contain_text("已回填")
        assert_no_i18n_keys(page.locator("main").inner_text())

        page.locator(".language-button").click()
        expect(
            page.get_by_role("region", name="Common history window").first
        ).to_be_visible()
        assert_no_i18n_keys(page.locator("main").inner_text())
    finally:
        offline_etf._catalog.cache_clear()
        offline_etf._metadata.cache_clear()


def test_e8_smart_holdings_import_and_one_click_cio_brief(
    page, server_url, monkeypatch
):
    """E8: Smart CSV holdings import with secondary confirmation + one-click 4-part CIO brief."""
    from agent import service
    from api import agent_routes

    server_loop = None

    async def brief_turn(self, turn, message):
        nonlocal server_loop
        server_loop = asyncio.get_running_loop()
        self.mcp.turn = turn
        await self.mcp.call(
            "get_portfolio_diagnostics", {"include_previous_comparison": True}
        )
        brief = (
            "① 本月为何这样买/卖：优先用本月新增资金补齐低配基金，控制交易成本。\n"
            "② 相比上月配置漂移变化：本次为首次审计记录，暂无上月基线可供对比。\n"
            "③ 滞留 Cash 与复查条件：剩余现金严格留存用于应急底线保护，下月定投日前复查。\n"
            "④ 当前组合最大的 1 个隐性风险点：权益类标的集中度偏高（历史风险仅为估计）。"
        )
        turn.publish_text(0, 0, brief, replace=False)

    monkeypatch.setattr(service.CodexClient, "run", brief_turn)

    def ready():
        return dict(enabled=True, configured=True)

    monkeypatch.setattr(service, "status", ready)
    monkeypatch.setattr(agent_routes.ModelCatalog, "load", offline_models)
    monkeypatch.setattr(agent_routes, "codex_status", ready)
    isolated = service.AgentService()
    monkeypatch.setattr(agent_routes, "SERVICE", isolated)
    monkeypatch.setattr(agent_routes, "LOCAL_ORIGINS", [server_url])
    _, weights = start_and_confirm(page)
    open_monthly_step1(page)
    page.locator("#workbench-monthly-budget").fill("2000")
    page.get_by_role("button", name="下一步：核对持仓").click()

    # Open Smart Holdings Import modal and paste a multi-month household CSV
    page.get_by_role("button", name="AI 智能录入 / 导入 CSV").click()
    modal = page.get_by_role("dialog")
    modal.get_by_role("tab", name="粘贴文本 / 表格").click()
    first_code, second_code = list(FUND_NAMES)[:2]
    csv_text = "\n".join(
        [
            "资产名称,分类,渠道,家庭角色,2026年11月,2026年9月,更新日期",
            f"{FUND_NAMES[first_code]},基金,支付宝,家庭共享,2500.00,2000.00,2026-11-29",
            f"{FUND_NAMES[first_code]},基金,京东金融,宝宝,1500.00,1000.00,2026-11-29",
            f"{FUND_NAMES[second_code]},债券,支付宝,家庭共享,3000.00,2800.00,2026-11-29",
            "余额宝,现金,支付宝,家庭共享,1200.00,900.00,2026-11-29",
            "公积金,住房公积金,公积金,宝宝,98000.00,90000.00,2026-11-29",
        ]
    )
    modal.locator("#holdings-paste-text").fill(csv_text)
    modal.get_by_role("button", name="开始智能解析").click()

    # Verify aggregated multi-channel amount (2500 + 1500 = 4000) & confirm write
    expect(modal.get_by_text("¥4000.00", exact=True)).to_be_visible()
    expect(modal.get_by_text("¥1200.00", exact=True).first).to_be_visible()
    modal.get_by_role("button", name="确认写入持仓与现金").click()
    expect(page.locator(f"#holding-{first_code}")).to_have_value("4000")
    expect(page.locator(f"#holding-{second_code}")).to_have_value("3000")
    assert confirmed_weights(page) == weights

    # Generate monthly plan and trigger One-Click CIO Review Brief
    submitted, _ = recommend(page)
    assert submitted["current_holdings"][first_code] == 4000
    assert submitted["current_cash"] == 1200

    page.get_by_role("button", name="一键生成本月 CIO 复盘简报").click()
    drawer = page.locator("#workbench-agent")
    expect(drawer).to_be_visible()
    drawer.get_by_role("checkbox").check()
    expect(drawer.locator(".ic-brief-card")).to_have_count(4, timeout=15_000)
    expect(drawer.get_by_text("本月为何这样买/卖")).to_be_visible()
    expect(drawer.get_by_text("相比上月配置漂移变化")).to_be_visible()
    expect(drawer.get_by_text("滞留 Cash 与复查条件")).to_be_visible()
    expect(drawer.get_by_text("当前组合最大的 1 个隐性风险点")).to_be_visible()
    assert_no_i18n_keys(drawer.inner_text())

    # Verify zero horizontal overflow on desktop viewport
    overflow = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 1
    asyncio.run_coroutine_threadsafe(isolated.close(), server_loop).result(timeout=10)


def test_browser_login_drawer(page, server_url, monkeypatch):
    """Exercise popup, local OAuth status refresh, and separate chat consent."""
    from api import agent_routes
    from agent import codex_client, service

    signed_in = Event()

    def status():
        return dict(enabled=True, configured=signed_in.is_set())

    class Login:
        def __init__(self, slots):
            pass

        async def start(self, *, login_only):
            assert login_only

        async def rpc(self, method, params):
            assert method == "account/login/start"
            return dict(
                type="chatgpt",
                loginId="synthetic",
                authUrl="https://auth.openai.com/oauth/authorize?state=fixture",
            )

        async def read(self):
            assert await asyncio.to_thread(signed_in.wait, 15)
            return dict(
                method="account/login/completed",
                params=dict(loginId="synthetic", success=True),
            )

        async def close(self):
            pass

    monkeypatch.setattr(agent_routes, "SERVICE", service.AgentService())
    monkeypatch.setattr(agent_routes.ModelCatalog, "load", offline_models)
    monkeypatch.setattr(agent_routes, "codex_status", status)
    monkeypatch.setattr(codex_client, "status", status)
    monkeypatch.setattr(codex_client, "executable", lambda: "fixture")
    monkeypatch.setattr(codex_client, "CodexClient", Login)
    page.context.route(
        "https://auth.openai.com/oauth/authorize**",
        lambda route: route.fulfill(
            body="Synthetic authorization", content_type="text/plain"
        ),
    )
    page.goto("/")
    page.locator(".agent-fab").click()
    drawer = page.locator("#workbench-agent")
    with page.expect_popup() as popup:
        drawer.get_by_role("button", name="使用 ChatGPT 登录").click()
    expect(popup.value.locator("body")).to_have_text("Synthetic authorization")
    expect(drawer.get_by_role("button", name="取消登录")).to_be_visible()
    signed_in.set()
    expect(drawer.get_by_role("checkbox")).not_to_be_checked()
    expect(drawer.get_by_text("Codex", exact=True)).to_be_visible()
    popup.value.close()
