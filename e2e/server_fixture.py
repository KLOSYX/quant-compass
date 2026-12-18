"""Serve the real app with deterministic provider data on a loopback socket."""

from contextlib import contextmanager
from pathlib import Path
import os
import socket
from threading import Thread
from time import monotonic, sleep

import numpy as np
import pandas as pd
import pytest
import requests
import uvicorn
from starlette.staticfiles import StaticFiles


ROOT = Path(__file__).resolve().parents[1]
FUND_NAMES = {
    "990001": "Offline Equity",
    "990002": "Offline Bond",
    "990003": "Offline Money Market",
}
HISTORY_END = "2025-12-31"
SNAPSHOT_TIME = pd.Timestamp(f"{HISTORY_END} 16:00:00", tz="UTC")


def offline_navs():
    dates = pd.bdate_range("2016-12-01", HISTORY_END)
    day = np.arange(len(dates))
    recent = dates.year >= 2023
    # A change in relative returns gives E3 different candidates when it changes
    # the analysis window. Independent cycles keep the covariance nonsingular.
    returns = {
        "990001": np.where(recent, 0.00018, 0.00065)
        + 0.005 * np.sin(day / 8)
        + 0.002 * np.cos(day / 3),
        "990002": np.where(recent, 0.00048, 0.00017)
        + 0.002 * np.cos(day / 11)
        + 0.001 * np.sin(day / 4),
        "990003": 0.000065 + 0.000008 * np.sin(day / 13),
    }
    return {
        code: pd.Series(np.exp(np.cumsum(values)), index=dates, name=code)
        for code, values in returns.items()
    }


@contextmanager
def patched_app(audit_path):
    build = ROOT / "frontend" / "build"
    if not (build / "index.html").is_file():
        raise RuntimeError(
            "Build the frontend first with npm --prefix frontend run build"
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT / "backend"))
        import main
        from api import routes
        from unittest.mock import Mock

        clock = Mock(wraps=pd)
        clock.Timestamp = Mock(wraps=pd.Timestamp)
        clock.Timestamp.now.return_value = SNAPSHOT_TIME + pd.Timedelta(days=1)
        patch.setattr(routes, "pd", clock)
        from core import data
        from core.domain import ReturnQuality

        patch.setenv("QUANT_COMPASS_AUDIT_DB", str(audit_path))
        patch.setenv(
            "QUANT_COMPASS_AGENT_SETTINGS_PATH",
            str(audit_path.with_name("agent_settings.json")),
        )
        navs = offline_navs()
        fund_list = pd.DataFrame(
            {
                "基金简称": list(FUND_NAMES.values()),
                "基金类型": ["股票型", "债券型", "货币型"],
            },
            index=pd.Index(FUND_NAMES, name="基金代码"),
        )
        snapshot_builder = data.build_market_snapshot

        def get_nav(code, _fund_type):
            nav = navs[code].copy()
            nav.attrs["return_quality"] = ReturnQuality(
                status="verified",
                corporate_action_coverage_complete=True,
                reconciliation_tolerance=0.0,
                availability_quality="observed",
            )
            return nav

        def build_offline_snapshot(**kwargs):
            kwargs.update(
                source="e2e:offline-v1",
                fetched_at=SNAPSHOT_TIME,
                available_at=dict.fromkeys(kwargs["price_series"], SNAPSHOT_TIME),
            )
            return snapshot_builder(**kwargs)

        def deny_http(_session, method, url, *_args, **_kwargs):
            pytest.fail(f"Unexpected outbound server request: {method} {url}")

        patch.setattr(data, "_get_fund_list", lambda: fund_list)
        patch.setattr(data, "_get_fund_nav", get_nav)
        patch.setattr(data, "build_market_snapshot", build_offline_snapshot)
        patch.setattr(requests.Session, "request", deny_http)

        # Replace the development-root fallback or an existing static mount.
        # This always exercises the production bundle built in this checkout.
        patch.setattr(
            main.app.router,
            "routes",
            [
                route
                for route in main.app.routes
                if getattr(route, "path", None) not in ("", "/")
            ],
        )
        main.app.mount("/", StaticFiles(directory=build, html=True), name="e2e-static")
        yield main.app


@contextmanager
def serve_offline(audit_path):
    with patched_app(audit_path) as app, socket.socket() as listener:
        listener.bind(
            ("127.0.0.1", int(os.getenv("QUANT_COMPASS_E2E_AGENT_PORT", "0")))
        )
        host, port = listener.getsockname()
        server = uvicorn.Server(
            uvicorn.Config(app, host=host, port=port, log_level="warning", ws="none")
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.01)
            if not server.started:
                raise RuntimeError("The offline FastAPI server did not start")
            yield f"http://{host}:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive(), "The offline FastAPI server did not stop"
