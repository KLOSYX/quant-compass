"""Own the real browser and preserve evidence for failed journeys."""

import json

from playwright.sync_api import sync_playwright
import pytest

from server_fixture import serve_offline


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.when == "call":
        item.e2e_call_failed = report.failed
    return report


@pytest.fixture(scope="session")
def server_url(tmp_path_factory):
    audit_path = tmp_path_factory.mktemp("e2e-audit") / "audit.sqlite3"
    with serve_offline(audit_path) as url:
        yield url


@pytest.fixture(scope="session")
def chromium():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def page(chromium, server_url, request, tmp_path):
    errors = []
    api_responses = []
    context = chromium.new_context(
        base_url=server_url,
        viewport={"width": 1440, "height": 1000},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        service_workers="block",
        accept_downloads=True,
    )

    def route_offline(route):
        url = route.request.url
        if url.startswith(f"{server_url}/"):
            route.continue_()
        elif route.request.resource_type == "stylesheet" and url.startswith(
            "https://fonts.googleapis.com/css2?family=Outfit:"
        ):
            # The app's optional web font falls back to its system font offline.
            route.fulfill(status=200, content_type="text/css", body="")
        else:
            errors.append(f"Unexpected external request: {route.request.method} {url}")
            route.abort()

    def check_response(response):
        if response.status >= 400:
            errors.append(
                f"HTTP {response.status} {response.request.method} {response.url}"
            )
        if response.url.rsplit("/", 1)[-1] in {"analyze", "current_recommendation"}:
            api_responses.append(response)

    def check_console(message):
        if message.type == "error":
            errors.append(f"Console error: {message.text}")

    context.route("**/*", route_offline)
    context.on("response", check_response)
    context.on("console", check_console)
    context.on(
        "page",
        lambda page: page.on(
            "pageerror", lambda error: errors.append(f"Page error: {error}")
        ),
    )
    context.tracing.start(screenshots=True, snapshots=True)
    browser_page = context.new_page()
    browser_page.set_default_timeout(15_000)
    browser_page.clock.set_fixed_time("2025-12-31T08:00:00+08:00")
    try:
        yield browser_page
    finally:
        try:
            if errors or getattr(request.node, "e2e_call_failed", False):
                evidence = []
                for response in api_responses:
                    try:
                        body = response.json()
                    except Exception as error:
                        body = str(error)
                    evidence.append(
                        {
                            "url": response.url,
                            "status": response.status,
                            "request": response.request.post_data,
                            "response": body,
                        }
                    )
                (tmp_path / "browser-diagnostics.json").write_text(
                    json.dumps(
                        {"errors": errors, "api": evidence},
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                context.tracing.stop(path=tmp_path / "browser-trace.zip")
                if not browser_page.is_closed():
                    browser_page.screenshot(
                        path=tmp_path / "failure.png", full_page=True
                    )
            else:
                context.tracing.stop()
        finally:
            context.close()
        assert not errors, "\n".join(errors)
