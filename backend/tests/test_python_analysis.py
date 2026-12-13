"""Tests for the sandboxed run_python_analysis tool and statistical computing packages."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from agent import python_analysis
from agent.python_analysis import PYTHON_ANALYSIS_TOOL
from agent.tools import PROJECTION_BYTES, encode_json, execute_bounded
from core.domain import ReturnQuality
from core.market_data import build_market_snapshot
from main import app
from tests import agent_fixtures
from tests.agent_fixtures import audit_tables

common_recommendation = agent_fixtures.common_recommendation


def test_python_analysis_supports_all_statistical_packages_without_saved_plan(
    common_recommendation,
):
    _, _, _, context, _ = common_recommendation
    no_plan = context.model_copy(
        update={
            "plan": context.plan.model_copy(
                update={"status": "missing", "decision_hash": None, "meta": None}
            )
        }
    )
    code = """
import math
import numpy as np
import pandas as pd
from scipy import stats, optimize
import statsmodels.api as sm
from statsmodels.tsa.stattools import adfuller
from sklearn.decomposition import PCA
from sklearn.covariance import LedoitWolf
from sklearn.cluster import KMeans
from arch.bootstrap import StationaryBootstrap

rng = np.random.default_rng(42)
x = rng.normal(0.001, 0.015, 120)
y = 1.2 * x + rng.normal(0.0, 0.005, 120)
df = pd.DataFrame({"x": x, "y": y})

ols = sm.OLS(df["y"], sm.add_constant(df["x"])).fit()
adf_p = float(adfuller(x)[1])
pca = PCA(n_components=1).fit(df)
lw = LedoitWolf().fit(df).covariance_
km = KMeans(n_clusters=2, n_init=2, random_state=42).fit(df)
opt = optimize.minimize_scalar(lambda t: (t - 0.35) ** 2, bounds=(0, 1), method="bounded")
bs = StationaryBootstrap(5, x, seed=42)
boot_means = [float(data[0].mean()) for data, _ in bs.bootstrap(20)]

print(f"beta={ols.params['x']:.4f}")
result = {
    "beta": round(float(ols.params["x"]), 4),
    "r2": round(float(ols.rsquared), 4),
    "skew": round(float(stats.skew(x)), 4),
    "adf_p": round(adf_p, 4),
    "pca_evr": round(float(pca.explained_variance_ratio_[0]), 4),
    "lw_shape": list(lw.shape),
    "km_labels": len(set(km.labels_.tolist())),
    "opt_x": round(float(opt.x), 4),
    "boot_count": len(boot_means),
    "market_data_status": market_data_status,
}
"""
    outcome = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        no_plan,
        {"code": code, "purpose": "Verify stats stack", "include_workbench_data": True},
    )
    assert outcome.status == "ok", outcome.error
    res = outcome.data["result"]
    assert res["lw_shape"] == [2, 2]
    assert res["km_labels"] == 2
    assert res["opt_x"] == pytest.approx(0.35, abs=1e-4)
    assert res["boot_count"] == 20
    assert 0.8 < res["beta"] < 1.6
    assert 0.5 < res["r2"] < 1.0
    assert res["market_data_status"] == "unavailable"
    assert "beta=" in outcome.data["stdout"]
    assert "code" not in outcome.model_data
    assert set(outcome.data["packages_used"]) >= {
        "arch",
        "math",
        "numpy",
        "pandas",
        "scipy",
        "sklearn",
        "statsmodels",
    }


def test_python_analysis_loads_verified_series_and_blocks_private_holdings(
    common_recommendation, monkeypatch
):
    path, payload, _, context, get_data = common_recommendation
    index = pd.bdate_range("2025-09-01", "2026-11-27")
    rates = np.sin(np.arange(len(index))) * 0.006 + 0.0004
    nav = pd.DataFrame(
        {"Z": np.cumprod(1 + rates), "A": np.cumprod(1 - 0.5 * rates), "RiskFree": 1.0},
        index=index,
    )
    nav.attrs["return_quality"] = {c: ReturnQuality("verified", True) for c in nav}
    get_data.return_value = (nav, {"Z": "Z", "A": "A"}, [])
    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=payload)
    assert response.status_code == 200, response.text
    decision_hash = response.json()["decision_hash"]
    bound = context.model_copy(
        update={
            "plan": context.plan.model_copy(update={"decision_hash": decision_hash})
        }
    )

    before_ledger = (audit_tables(path), path.read_bytes())
    monkeypatch.setenv("GEMINI_API_KEY", "secret-gemini-key")
    monkeypatch.setenv("OPENAI_API_KEY", "secret-openai-key")
    monkeypatch.setenv("QUANT_COMPASS_AUDIT_DB", str(path))

    code = """
import numpy as np
weights = {k: float(v) for k, v in confirmed_target_weights.items() if k in returns_df.columns}
w_arr = np.array([weights[c] for c in returns_df.columns])
w_arr = w_arr / w_arr.sum()
port_ret = returns_df.dropna().to_numpy() @ w_arr
var_95 = float(np.quantile(port_ret, 0.05))
cvar_95 = float(port_ret[port_ret <= var_95].mean())
sharpe = float((port_ret.mean() * 252 - (risk_free_rate or 0.0)) / (port_ret.std(ddof=1) * np.sqrt(252)))

result = {
    "verified_cols": sorted(returns_df.columns.tolist()),
    "unavailable": unavailable_assets,
    "as_of": as_of[:10],
    "sharpe": round(sharpe, 4),
    "cvar_95": round(cvar_95, 6),
    "has_current_holdings": "current_holdings" in workbench,
    "has_executable_weight": "executable_weight" in workbench,
    "has_decision_hash": "decision_hash" in workbench,
}
"""
    outcome = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        bound,
        {"code": code, "purpose": "Portfolio Sharpe and 95% CVaR"},
    )
    assert outcome.status == "ok", outcome.error
    res = outcome.data["result"]
    assert res["verified_cols"] == ["A", "Z"]
    assert res["unavailable"] == {"RiskFree": "observed_risk_free_series_unavailable"}
    assert res["as_of"] == "2026-11-29"
    assert res["cvar_95"] < 0
    assert res["has_current_holdings"] is False
    assert res["has_executable_weight"] is False
    assert res["has_decision_hash"] is False
    assert (audit_tables(path), path.read_bytes()) == before_ledger


def test_python_analysis_excludes_unverified_eastmoney_series(common_recommendation):
    _, payload, _, context, get_data = common_recommendation
    nav, names, warnings = get_data.return_value
    axis = pd.bdate_range("2026-08-01", "2026-11-27")
    repeated = pd.Series([1 + (i // 15) * 0.03 for i in range(len(axis))], index=axis)
    cutoff = pd.Timestamp("2026-11-27T10:00:00Z")
    nav.attrs["market_snapshot"] = build_market_snapshot(
        price_series={c: repeated for c in nav},
        corporate_actions=(),
        return_quality=nav.attrs["return_quality"],
        source="akshare:eastmoney",
        fetched_at=cutoff,
    )
    get_data.return_value = nav, names, warnings
    with TestClient(app) as client:
        response = client.post("/api/current_recommendation", json=payload)
    assert response.status_code == 200
    bound = context.model_copy(
        update={
            "plan": context.plan.model_copy(
                update={"decision_hash": response.json()["decision_hash"]}
            )
        }
    )
    outcome = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        bound,
        {
            "code": "result = {'status': market_data_status, 'cols': list(nav_df.columns), 'unavail': unavailable_assets}"
        },
    )
    assert outcome.status == "ok", outcome.error
    assert outcome.data["result"]["status"] == "unavailable"
    assert outcome.data["result"]["cols"] == []
    assert outcome.data["result"]["unavail"]["Z"] == "observation_dates_unverified"


@pytest.mark.parametrize(
    "bad_code",
    [
        "import os\nresult = os.environ",
        "import sys\nresult = sys.path",
        "import subprocess\nsubprocess.run(['echo', 'hi'])",
        "import socket\nsocket.socket()",
        "import pathlib\npathlib.Path('.').iterdir()",
        "import sqlite3",
        "import requests",
        "import httpx",
        "import akshare",
        "import enum\nenum.bltns.eval('1+1')",
        "import typing\ntyping.sys.modules",
        "import dataclasses\ndataclasses.sys",
        "import fractions\nfractions.sys",
        "import statistics\nstatistics.sys",
        "import tabulate\ntabulate.io",
        "import operator\noperator.attrgetter('__globals__')",
        "from operator import attrgetter",
        "import random\nrandom._os",
        "import numpy as np\nnp.array([1, 2]).tofile('x.bin')",
        "import numpy.ctypeslib",
        "from numpy.lib.npyio import DataSource",
        "import pandas as pd\npd.read_csv('anything.csv')",
        "import pandas.io.parsers.readers",
        "from pandas.io.pickle import read_pickle",
        "import scipy.io",
        "import sklearn.datasets",
        "import statsmodels.iolib",
        "import statsmodels.datasets",
        "import arch.data",
        "'{0.__class__.__base__}'.format(())",
        "'{0.__class__}'.format_map({})",
        "from . import something",
        "open('secret.txt', 'w')",
        "eval('1+1')",
        "exec('x=1')",
        "compile('1+1', '', 'eval')",
        "getattr([], 'append')",
        "globals()",
        "locals()",
        "__import__('os')",
        "x = ().__class__.__mro__[1].__subclasses__()",
        "x = (1).__dict__",
    ],
)
def test_python_analysis_blocks_unsafe_ast_constructs(common_recommendation, bad_code):
    _, _, _, context, _ = common_recommendation
    outcome = PYTHON_ANALYSIS_TOOL.execute(
        context, {"code": bad_code, "include_workbench_data": False}
    )
    assert outcome.status == "error"
    assert outcome.error["code"] == "DISALLOWED_CODE"


@pytest.mark.parametrize(
    "runtime_blocked_code",
    [
        "import pandas as pd\npd.DataFrame({'a': [1]}).to_csv('out.csv')",
        "import numpy as np\nnp.load('x.npy')",
        "X = type('Evil', (), {})",
    ],
)
def test_python_analysis_blocks_runtime_io_and_dynamic_types(
    common_recommendation, runtime_blocked_code
):
    _, _, _, context, _ = common_recommendation
    outcome = PYTHON_ANALYSIS_TOOL.execute(
        context, {"code": runtime_blocked_code, "include_workbench_data": False}
    )
    assert outcome.status == "error"
    assert outcome.error["code"] == "EXECUTION_ERROR"


def test_python_analysis_handles_syntax_errors_nan_inf_bounds_and_timeout(
    common_recommendation, monkeypatch
):
    _, _, _, context, _ = common_recommendation

    syntax = PYTHON_ANALYSIS_TOOL.execute(
        context, {"code": "def broken(:", "include_workbench_data": False}
    )
    assert syntax.status == "error" and syntax.error["code"] == "SYNTAX_ERROR"

    non_finite = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        context,
        {
            "code": "import math\nresult = {'nan': float('nan'), 'inf': math.inf, 'ok': 1.5}",
            "include_workbench_data": False,
        },
    )
    assert non_finite.status == "ok", non_finite.error
    assert non_finite.data["non_finite_sanitized"] is True
    assert non_finite.data["result"] == {"nan": None, "inf": None, "ok": 1.5}
    json.loads(encode_json(non_finite.model_data))

    noisy_stdout = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        context,
        {
            "code": "print('A' * 15000)\nresult = {'done': True}",
            "include_workbench_data": False,
        },
    )
    assert noisy_stdout.status == "ok", noisy_stdout.error
    assert noisy_stdout.model_data["stdout_truncated"] is True
    assert len(encode_json(noisy_stdout.model_data).encode("utf-8")) <= PROJECTION_BYTES

    huge_result = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        context,
        {
            "code": "result = {'items': [round(i * 0.123456, 6) for i in range(1200)]}",
            "include_workbench_data": False,
        },
    )
    assert huge_result.status == "error"
    assert huge_result.error["code"] == "RESULT_TOO_LARGE"

    too_many_elements = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        context,
        {
            "code": "result = list(range(2500))",
            "include_workbench_data": False,
        },
    )
    assert too_many_elements.status == "error"
    assert too_many_elements.error["code"] == "RESULT_TOO_LARGE"

    huge_string = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        context,
        {
            "code": "result = 'x' * 9000",
            "include_workbench_data": False,
        },
    )
    assert huge_string.status == "error"
    assert huge_string.error["code"] == "RESULT_TOO_LARGE"

    # `class` requires `__build_class__`, which is omitted from `_sandbox_builtins()`.
    class_def_blocked = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        context,
        {
            "code": "class Bad:\n    pass",
            "include_workbench_data": False,
        },
    )
    assert class_def_blocked.status == "error"
    assert class_def_blocked.error["code"] == "EXECUTION_ERROR"

    from agent import python_sandbox_runner

    class BrokenStrObj:
        def __str__(self):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        python_sandbox_runner._to_json_safe(BrokenStrObj())

    monkeypatch.setattr(python_analysis, "SUBPROCESS_TIMEOUT_SEC", 0.5)
    timed_out = PYTHON_ANALYSIS_TOOL.execute(
        context, {"code": "while True:\n    pass", "include_workbench_data": False}
    )
    assert timed_out.status == "error"
    assert timed_out.error["code"] == "ANALYSIS_TIMEOUT"
    assert timed_out.error["retryable"] is True


def test_python_sandbox_audit_hook_blocks_file_network_and_process_access(
    tmp_path, monkeypatch
):
    import subprocess
    import sys

    from agent import python_sandbox_runner

    secret_file = tmp_path / "agent_settings.json"
    secret_file.write_text('{"api_key": "secret"}', encoding="utf-8")
    # Probe the runner's audit hook directly in an isolated subprocess where only safe modules are imported.
    probe = f"""
import ctypes, os, socket, subprocess, sys
sys.path.insert(0, {str(python_sandbox_runner.__file__.rsplit("python_sandbox_runner.py", 1)[0])!r})
import python_sandbox_runner as r
r._install_audit_hook(r._python_lib_roots())
results = {{}}
for label, fn in [
    ("read_secret", lambda: open({str(secret_file)!r}, "r")),
    ("write_file", lambda: open({str(tmp_path / "out.txt")!r}, "w")),
    ("listdir_tmp", lambda: os.listdir({str(tmp_path)!r})),
    ("socket_new", lambda: socket.socket()),
    ("popen", lambda: subprocess.Popen(["echo", "hi"])),
    ("ctypes_cdll_bare", lambda: ctypes.CDLL("msvcrt" if os.name == "nt" else "libc.so.6")),
    ("ctypes_cdll_none", lambda: sys.audit("ctypes.dlopen", None) if os.name == "nt" else ctypes.CDLL(None)),
]:
    try:
        fn()
        results[label] = "ALLOWED"
    except PermissionError:
        results[label] = "BLOCKED"
print(_json.dumps(results))
"""
    probe = probe.replace("_json.dumps", "__import__('json').dumps")
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(proc.stdout) == {
        "read_secret": "BLOCKED",
        "write_file": "BLOCKED",
        "listdir_tmp": "BLOCKED",
        "socket_new": "BLOCKED",
        "popen": "BLOCKED",
        "ctypes_cdll_bare": "BLOCKED",
        "ctypes_cdll_none": "BLOCKED",
    }


def test_python_analysis_filters_stale_removed_assets_from_fees_and_limits(
    common_recommendation,
):
    _, _, _, context, _ = common_recommendation
    subset = context.model_copy(
        update={
            "assets": [a for a in context.assets if a.code != "Z"],
            "confirmed_target_weights": None,
            "plan": context.plan.model_copy(update={"status": "stale"}),
        }
    )
    outcome = execute_bounded(
        PYTHON_ANALYSIS_TOOL,
        subset,
        {
            "code": "result = {'buy_fees': sorted(fees_and_limits['buy_fees']), 'limits': sorted(fees_and_limits['investment_limits'])}"
        },
    )
    assert outcome.status == "ok", outcome.error
    assert outcome.data["result"]["buy_fees"] == ["A", "RiskFree"]
    assert outcome.data["result"]["limits"] == []
