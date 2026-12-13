"""Sandboxed Python execution tool for statistical and quantitative workbench analysis."""

from __future__ import annotations

import ast
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic
from typing import Annotated, Mapping

from pydantic import Field, ValidationError, field_validator

from agent.python_sandbox_runner import ALLOWED_IMPORTS, FORBIDDEN_SUBMODULE_PREFIXES
from agent.read_tools import saved_plan
from agent.tool_schemas import PARAMETERS
from agent.tools import (
    CARD_BYTES,
    PROJECTION_BYTES,
    LocalTool,
    ToolOutcome,
    encode_json,
    tool_failure,
)
from agent.workbench_context import StrictModel, WorkbenchContext
from core.audit_store import AuditUnavailable
from core.decision_replay import ReplayError
from core.portfolio_diagnostics import (
    adjacent_daily_returns,
    verified_total_return_series,
)

_RUNNER_PATH = Path(__file__).with_name("python_sandbox_runner.py")
SUBPROCESS_TIMEOUT_SEC = 20
_CARD_STDOUT_LIMIT = 12_000
_MODEL_STDOUT_LIMIT = 3_500

FORBIDDEN_NAMES = frozenset(
    {
        "breakpoint",
        "compile",
        "delattr",
        "dir",
        "eval",
        "exec",
        "exit",
        "getattr",
        "globals",
        "help",
        "input",
        "locals",
        "memoryview",
        "open",
        "quit",
        "setattr",
        "vars",
    }
)

FORBIDDEN_ATTRS = frozenset(
    {
        "DataSource",
        "HDFStore",
        "ag_code",
        "ag_frame",
        "cr_code",
        "cr_frame",
        "cr_origin",
        "ctypeslib",
        "f_back",
        "f_builtins",
        "f_code",
        "f_globals",
        "f_locals",
        "format",
        "format_map",
        "fromfile",
        "func_code",
        "func_globals",
        "gi_code",
        "gi_frame",
        "gi_yieldfrom",
        "mro",
        "read_clipboard",
        "read_csv",
        "read_excel",
        "read_feather",
        "read_fwf",
        "read_html",
        "read_json",
        "read_orc",
        "read_parquet",
        "read_pickle",
        "read_sas",
        "read_spss",
        "read_sql",
        "read_sql_query",
        "read_sql_table",
        "read_stata",
        "read_xml",
        "subclasses",
        "to_excel",
        "to_feather",
        "to_hdf",
        "to_parquet",
        "to_pickle",
        "to_sql",
        "to_stata",
        "to_xml",
        "tofile",
    }
)


def _is_forbidden_submodule(module_name: str) -> bool:
    return any(
        module_name == prefix or module_name.startswith(prefix + ".")
        for prefix in FORBIDDEN_SUBMODULE_PREFIXES
    )


class PythonAnalysisArgs(StrictModel):
    code: Annotated[str, Field(min_length=1, max_length=8000)]
    purpose: Annotated[str, Field(max_length=160)] = ""
    include_workbench_data: bool = True

    @field_validator("code")
    @classmethod
    def require_non_empty_code(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Code cannot be blank")
        return value


def validate_python_code(code: str) -> list[str]:
    """Validate AST against the statistical-computing whitelist before execution."""
    tree = ast.parse(code, mode="exec")
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_IMPORTS or _is_forbidden_submodule(alias.name):
                    raise ValueError(
                        f"Import of {alias.name!r} is not permitted in the analysis sandbox."
                    )
                imported.add(root)
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or not node.module:
                raise ValueError(
                    "Relative imports are not permitted in the analysis sandbox."
                )
            root = node.module.split(".", 1)[0]
            if root not in ALLOWED_IMPORTS or _is_forbidden_submodule(node.module):
                raise ValueError(
                    f"Import of {node.module!r} is not permitted in the analysis sandbox."
                )
            for alias in node.names:
                if _is_forbidden_submodule(f"{node.module}.{alias.name}"):
                    raise ValueError(
                        f"Import of {node.module}.{alias.name!r} is not permitted in the analysis sandbox."
                    )
            imported.add(root)
        elif isinstance(node, ast.Name):
            if node.id.startswith("__") or node.id in FORBIDDEN_NAMES:
                raise ValueError(
                    f"Identifier {node.id!r} is not permitted in the analysis sandbox."
                )
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in FORBIDDEN_ATTRS:
                raise ValueError(
                    f"Attribute {node.attr!r} is not permitted in the analysis sandbox."
                )
    return sorted(imported)


def _clean_subprocess_env() -> dict[str, str]:
    env = {
        "PYTHONUTF8": "1",
        "PYTHONNOUSERSITE": "1",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
    }
    if os.name == "nt":
        for key in ("SYSTEMROOT", "WINDIR", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def _build_workbench_payload(context: WorkbenchContext) -> dict:
    payload: dict = {
        "assets": [asset.model_dump() for asset in context.assets],
        "confirmed_target_weights": (
            dict(context.confirmed_target_weights)
            if context.confirmed_target_weights is not None
            else None
        ),
        "budget": context.budget.model_dump() if context.budget is not None else None,
        "analysis": (
            context.analysis.model_dump(by_alias=True)
            if context.analysis is not None
            else None
        ),
        "plan_status": context.plan.status,
        "as_of": None,
        "market_data_status": "unavailable",
        "unavailable_assets": {},
        "risk_free_rate": None,
        "fees_and_limits": None,
        "nav_series": {},
        "daily_returns": {},
    }
    if not context.plan.decision_hash:
        return payload

    try:
        plan = saved_plan(context)
    except (ReplayError, AuditUnavailable, TypeError, KeyError, ValueError):
        return payload

    payload["as_of"] = plan.decision_input.as_of.isoformat()
    rf_item = plan.decision_input.market_snapshot.total_return_series.get("RiskFree")
    if (
        rf_item is not None
        and rf_item.source != "missing-risk-free-placeholder"
        and len(rf_item.values) >= 2
    ):
        days = (rf_item.values.index[-1] - rf_item.values.index[0]).days
        start_v = float(rf_item.values.iloc[0])
        end_v = float(rf_item.values.iloc[-1])
        if (
            days > 0
            and start_v > 0
            and end_v > 0
            and math.isfinite(start_v)
            and math.isfinite(end_v)
        ):
            rate = (end_v / start_v) ** (365.25 / days) - 1.0
            if math.isfinite(rate):
                payload["risk_free_rate"] = round(float(rate), 6)
    exec_ctx = plan.decision_input.execution_context
    approved_codes = {asset.code for asset in context.assets}
    payload["fees_and_limits"] = {
        "buy_fees": {k: v for k, v in exec_ctx.buy_fees.items() if k in approved_codes},
        "sell_fees": {
            k: v for k, v in exec_ctx.sell_fees.items() if k in approved_codes
        },
        "investment_limits": {
            code: (
                dict(cfg)
                if isinstance(cfg, Mapping)
                else cfg.model_dump()
                if hasattr(cfg, "model_dump")
                else cfg
            )
            for code, cfg in exec_ctx.investment_limits.items()
            if code in approved_codes
        },
        "min_purchase_amount": exec_ctx.min_purchase_amount,
    }

    nav_series: dict[str, list[list]] = {}
    daily_returns: dict[str, list[list]] = {}
    unavailable: dict[str, str] = {}
    for asset in context.assets:
        series, reason = verified_total_return_series(plan.decision_input, asset.code)
        if reason is not None or series is None:
            unavailable[asset.code] = reason or "unavailable"
            continue
        nav_pairs = [
            [ts.strftime("%Y-%m-%d"), float(val)]
            for ts, val in series.items()
            if math.isfinite(float(val))
        ]
        if nav_pairs:
            nav_series[asset.code] = nav_pairs
        ret_series = adjacent_daily_returns(series)
        ret_pairs = [
            [end_ts.strftime("%Y-%m-%d"), float(val)]
            for (_, end_ts), val in ret_series.items()
            if math.isfinite(float(val))
        ]
        if ret_pairs:
            daily_returns[asset.code] = ret_pairs

    payload["nav_series"] = nav_series
    payload["daily_returns"] = daily_returns
    payload["unavailable_assets"] = unavailable
    payload["market_data_status"] = "available" if nav_series else "unavailable"
    return payload


def _clip_text(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _bounded_outcomes(
    *,
    purpose: str,
    code: str,
    imported: list[str],
    wb_payload: dict | None,
    envelope: dict,
    elapsed_ms: int,
) -> ToolOutcome:
    raw_stdout = envelope.get("stdout") or ""
    raw_stderr = envelope.get("stderr") or ""
    stdout_clipped = bool(envelope.get("stdout_truncated"))
    card_stdout, card_clip = _clip_text(raw_stdout, _CARD_STDOUT_LIMIT)
    model_stdout, model_clip = _clip_text(raw_stdout, _MODEL_STDOUT_LIMIT)
    result_value = envelope.get("result")

    verified_assets = sorted(wb_payload["nav_series"]) if wb_payload is not None else []
    unavailable_assets = wb_payload["unavailable_assets"] if wb_payload else {}
    market_status = (
        wb_payload["market_data_status"] if wb_payload is not None else "not_requested"
    )
    as_of = wb_payload["as_of"] if wb_payload is not None else None

    data = {
        "kind": "python_analysis",
        "purpose": purpose or None,
        "code": code,
        "stdout": card_stdout,
        "stderr": raw_stderr[:1000] if raw_stderr else "",
        "stdout_truncated": stdout_clipped or card_clip,
        "has_result": bool(envelope.get("has_result")),
        "result": result_value,
        "non_finite_sanitized": bool(envelope.get("non_finite_sanitized")),
        "packages_used": imported,
        "workbench_data_loaded": wb_payload is not None,
        "market_data_status": market_status,
        "verified_assets": verified_assets,
        "unavailable_assets": unavailable_assets,
        "as_of": as_of,
        "elapsed_ms": elapsed_ms,
    }
    if (
        len(encode_json({"status": "ok", "data": data, "error": None}).encode("utf-8"))
        > CARD_BYTES
    ):
        return tool_failure(
            "RESULT_TOO_LARGE",
            "The analysis output exceeds 48 KiB. Print or assign a more compact summary.",
        )

    model_data = {
        "kind": "python_analysis",
        "purpose": purpose or None,
        "stdout": model_stdout,
        "stdout_truncated": stdout_clipped or model_clip,
        "has_result": bool(envelope.get("has_result")),
        "result": result_value,
        "non_finite_sanitized": bool(envelope.get("non_finite_sanitized")),
        "packages_used": imported,
        "market_data_status": market_status,
        "verified_assets": verified_assets,
        "unavailable_assets": unavailable_assets,
        "as_of": as_of,
        "elapsed_ms": elapsed_ms,
    }
    if len(encode_json(model_data).encode("utf-8")) > PROJECTION_BYTES:
        if model_stdout.strip():
            model_data["result"] = None
            model_data["result_omitted"] = True
            while (
                model_data["stdout"]
                and len(encode_json(model_data).encode("utf-8")) > PROJECTION_BYTES
            ):
                model_data["stdout"] = model_data["stdout"][
                    : max(0, len(model_data["stdout"]) // 2)
                ]
                model_data["stdout_truncated"] = True
        if len(encode_json(model_data).encode("utf-8")) > PROJECTION_BYTES:
            return tool_failure(
                "RESULT_TOO_LARGE",
                "The analysis output exceeds the 8 KiB model projection limit. Return a concise summary dict or scalar.",
            )

    return ToolOutcome("ok", data=data, model_data=model_data)


def _execute_python_analysis(
    context: WorkbenchContext, arguments: object
) -> ToolOutcome:
    try:
        args = PythonAnalysisArgs.model_validate(arguments)
    except ValidationError:
        return tool_failure("INVALID_INPUT", "Invalid Python analysis arguments.")

    try:
        imported = validate_python_code(args.code)
    except SyntaxError as exc:
        return tool_failure(
            "SYNTAX_ERROR",
            f"Python syntax error on line {exc.lineno or 1}: {exc.msg}.",
        )
    except ValueError as exc:
        return tool_failure("DISALLOWED_CODE", str(exc))

    wb_payload = (
        _build_workbench_payload(context) if args.include_workbench_data else None
    )
    runner_input = encode_json(
        {
            "code": args.code,
            "workbench_data": wb_payload,
            "packages_used": imported,
        }
    )
    started = monotonic()
    with tempfile.TemporaryDirectory(prefix="qc_py_") as tmpdir:
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(_RUNNER_PATH)],
                input=runner_input,
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=tmpdir,
                env=_clean_subprocess_env(),
                timeout=SUBPROCESS_TIMEOUT_SEC,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return tool_failure(
                "ANALYSIS_TIMEOUT",
                f"The Python analysis exceeded the {SUBPROCESS_TIMEOUT_SEC}s limit.",
                retryable=True,
            )

    elapsed_ms = int((monotonic() - started) * 1000)
    if proc.returncode != 0 or not proc.stdout.strip():
        return tool_failure(
            "EXECUTION_FAILED",
            "The Python analysis process failed before returning a result.",
        )

    try:
        envelope = json.loads(proc.stdout)
    except ValueError:
        return tool_failure(
            "EXECUTION_FAILED",
            "The Python analysis process returned malformed output.",
        )

    if not envelope.get("ok"):
        err_type = envelope.get("error_type") or "Error"
        err_msg = envelope.get("error_message") or "Execution failed."
        if err_type == "RESULT_TOO_LARGE":
            return tool_failure("RESULT_TOO_LARGE", err_msg)
        line = envelope.get("line")
        where = f" (line {line})" if line else ""
        return tool_failure("EXECUTION_ERROR", f"{err_type}{where}: {err_msg}")

    return _bounded_outcomes(
        purpose=args.purpose.strip(),
        code=args.code,
        imported=imported,
        wb_payload=wb_payload,
        envelope=envelope,
        elapsed_ms=elapsed_ms,
    )


PYTHON_ANALYSIS_TOOL = LocalTool(
    name="run_python_analysis",
    description=(
        "Execute restricted local Python statistical/quantitative code using numpy, pandas, "
        "scipy, statsmodels, scikit-learn (sklearn), and arch. When include_workbench_data=true, "
        "preloads read-only verified market series (nav_df, returns_df, nav_series, daily_returns), "
        "assets, confirmed_target_weights, budget, analysis, fees_and_limits, risk_free_rate, and as_of "
        "(never raw holdings). Assign concise summaries to `result` or print()."
    ),
    parameters=PARAMETERS["run_python_analysis"],
    execute=_execute_python_analysis,
)
