"""Opt-in proxy discovery with public-provider calls replaced by synthetic fixtures."""

import pandas as pd
from playwright.sync_api import expect

from server_fixture import offline_navs
from test_golden_journeys import ANALYZE_BUTTON, open_goal_step1, post_from_ui


def test_find_and_apply_earlier_share(page, monkeypatch, tmp_path):
    from core import data, proxy_catalog, proxy_search

    funds = data._get_fund_list().copy()
    funds.loc["990002"] = ["示例中短债C", "债券型-中短债"]
    funds.loc["990004"] = ["示例中短债A", "债券型-中短债"]
    monkeypatch.setattr(data, "_get_fund_list", lambda: funds)
    original = data._get_fund_nav
    older = offline_navs()["990002"]

    def nav(code, kind):
        if code not in {"990002", "990004"}:
            return original(code, kind)
        values = older.loc["2023-01":].copy() if code == "990002" else older.copy()
        values.attrs.update(original("990002", kind).attrs)
        values.attrs.update(total_return_reconciled=True, corporate_actions=())
        return values

    monkeypatch.setattr(data, "_get_fund_nav", nav)
    monkeypatch.setattr(proxy_search, "suggest_etf_proxies_for_fund", lambda *args: [])
    monkeypatch.setattr(proxy_catalog, "_summary", lambda *args: pd.DataFrame())
    monkeypatch.setattr(
        proxy_catalog, "_profile", lambda *args: ("示例债券指数", pd.NaT)
    )
    page.add_init_script("""
        localStorage.setItem('fundCodes', '["990001", "990002"]');
        localStorage.setItem('fundNames', '{"990001":"示例权益","990002":"示例中短债C"}');
        localStorage.setItem('startDate', '2020-01-01');
        localStorage.setItem('endDate', '2025-12-31');
    """)
    page.goto("/")
    open_goal_step1(page)
    _, check = post_from_ui(
        page, "check_history", page.get_by_role("button", name=ANALYZE_BUTTON)
    )
    assert check["history_window"]["common_months"] == 36
    _, report = post_from_ui(
        page,
        "history_proxy_search",
        page.get_by_role("button", name="搜索更早的历史代理"),
    )
    assert report["candidates"][0]["source"] == "fund_nav"
    review = page.get_by_role("region", name="测算前核对历史数据")
    option = review.get_by_role("checkbox")
    expect(option).not_to_be_checked()
    option.check()
    expect(review).to_contain_text("延长 36 个月")
    expect(review.get_by_test_id("confirm-history")).to_have_count(0)
    assert not page.evaluate(
        "JSON.parse(localStorage.getItem('fundHistoryProxies') || '{}')['990002']"
    )
    for width in (1100, 390):
        page.set_viewport_size({"width": width, "height": 950})
        assert review.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        review.screenshot(path=tmp_path / f"proxy-{width}.png")
    request, updated = post_from_ui(
        page,
        "check_history",
        review.get_by_role("button", name="确认选用 1 项并重新核对"),
    )
    assert request["history_proxies"] == {
        "990002": {"proxy_code": "990004", "source": "fund_nav"}
    }
    assert updated["history_window"]["common_months"] == 72
    expect(review.get_by_text("搜索更早的历史代理")).to_have_count(0)
