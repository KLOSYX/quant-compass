"""Isolated subprocess runner for agent statistical Python calculations."""

from __future__ import annotations

import builtins
import datetime as dt
import io
import json
import math
import sys
import traceback
from decimal import Decimal
from fractions import Fraction

ALLOWED_IMPORTS = frozenset(
    {
        "arch",
        "bisect",
        "cmath",
        "collections",
        "copy",
        "dataclasses",
        "datetime",
        "dateutil",
        "decimal",
        "enum",
        "fractions",
        "functools",
        "heapq",
        "itertools",
        "json",
        "math",
        "numbers",
        "numpy",
        "operator",
        "pandas",
        "random",
        "re",
        "scipy",
        "sklearn",
        "statistics",
        "statsmodels",
        "tabulate",
        "typing",
    }
)

MAX_CAPTURE_CHARS = 24_000
MAX_JSON_DEPTH = 16


def _io_disabled(*_args, **_kwargs):
    raise PermissionError("File and network I/O is disabled in the analysis sandbox.")


def _harden_numpy(np_mod) -> None:
    for attr in (
        "load",
        "save",
        "savez",
        "savez_compressed",
        "loadtxt",
        "savetxt",
        "genfromtxt",
        "fromfile",
        "memmap",
    ):
        if hasattr(np_mod, attr):
            setattr(np_mod, attr, _io_disabled)


def _harden_pandas(pd_mod) -> None:
    for attr in (
        "read_csv",
        "read_excel",
        "read_json",
        "read_sql",
        "read_sql_query",
        "read_sql_table",
        "read_parquet",
        "read_pickle",
        "read_html",
        "read_clipboard",
        "read_fwf",
        "read_feather",
        "read_orc",
        "read_sas",
        "read_spss",
        "read_stata",
        "read_xml",
        "HDFStore",
    ):
        if hasattr(pd_mod, attr):
            setattr(pd_mod, attr, _io_disabled)

    for cls in (pd_mod.DataFrame, pd_mod.Series):
        for writer in (
            "to_pickle",
            "to_parquet",
            "to_sql",
            "to_excel",
            "to_hdf",
            "to_feather",
            "to_stata",
            "to_xml",
        ):
            if hasattr(cls, writer):
                setattr(cls, writer, _io_disabled)
        for text_writer in ("to_csv", "to_json"):
            original = getattr(cls, text_writer, None)
            if callable(original) and not getattr(original, "_sandbox_wrapped", False):

                def _make_memory_only(fn):
                    def _wrapped(self, path_or_buf=None, *args, **kwargs):
                        if path_or_buf is not None:
                            raise PermissionError(
                                "Writing files is disabled in the analysis sandbox."
                            )
                        return fn(self, None, *args, **kwargs)

                    _wrapped._sandbox_wrapped = True
                    return _wrapped

                setattr(cls, text_writer, _make_memory_only(original))


def _safe_type(*args):
    if len(args) != 1:
        raise PermissionError("Dynamic class creation via 3-arg type() is disabled.")
    return builtins.type(args[0])


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError("Relative imports are disabled in the analysis sandbox.")
    root = name.split(".", 1)[0]
    if root not in ALLOWED_IMPORTS:
        raise ImportError(f"Module {root!r} is not permitted in the analysis sandbox.")
    module = builtins.__import__(name, globals, locals, fromlist, level)
    if root == "numpy":
        _harden_numpy(sys.modules.get("numpy", module))
    elif root == "pandas":
        _harden_pandas(sys.modules.get("pandas", module))
    return module


def _sandbox_builtins() -> dict[str, object]:
    safe_names = (
        "abs",
        "all",
        "any",
        "ascii",
        "bin",
        "bool",
        "bytearray",
        "bytes",
        "callable",
        "chr",
        "complex",
        "dict",
        "divmod",
        "enumerate",
        "filter",
        "float",
        "format",
        "frozenset",
        "hash",
        "hex",
        "int",
        "isinstance",
        "issubclass",
        "iter",
        "len",
        "list",
        "map",
        "max",
        "min",
        "next",
        "object",
        "oct",
        "ord",
        "pow",
        "print",
        "range",
        "repr",
        "reversed",
        "round",
        "set",
        "slice",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
        "ArithmeticError",
        "AssertionError",
        "AttributeError",
        "Exception",
        "FloatingPointError",
        "IndexError",
        "KeyError",
        "LookupError",
        "NotImplementedError",
        "OverflowError",
        "PermissionError",
        "RuntimeError",
        "StopIteration",
        "TypeError",
        "ValueError",
        "ZeroDivisionError",
    )
    allowed = {name: getattr(builtins, name) for name in safe_names}
    allowed["type"] = _safe_type
    allowed["__import__"] = _safe_import
    return allowed


class _BoundedBuffer(io.StringIO):
    def __init__(self, limit: int = MAX_CAPTURE_CHARS):
        super().__init__()
        self._limit = limit
        self._count = 0
        self.truncated = False

    def write(self, s: str) -> int:
        if not s:
            return 0
        remaining = self._limit - self._count
        if remaining <= 0:
            self.truncated = True
            return len(s)
        if len(s) > remaining:
            super().write(s[:remaining])
            self._count = self._limit
            self.truncated = True
            return len(s)
        written = super().write(s)
        self._count += written
        return written


def _to_json_safe(obj, *, depth: int = 0, flags: dict[str, bool] | None = None):
    if flags is None:
        flags = {"non_finite_sanitized": False}
    if depth > MAX_JSON_DEPTH:
        return str(obj)
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            flags["non_finite_sanitized"] = True
            return None
        return obj
    if isinstance(obj, (Decimal, Fraction)):
        value = float(obj)
        if not math.isfinite(value):
            flags["non_finite_sanitized"] = True
            return None
        return value
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    mod = type(obj).__module__
    name = type(obj).__name__
    if mod.startswith("numpy"):
        if "bool" in name:
            return bool(obj)
        if "integer" in name or "int" in name or "uint" in name:
            return int(obj)
        if "floating" in name or "float" in name:
            value = float(obj)
            if not math.isfinite(value):
                flags["non_finite_sanitized"] = True
                return None
            return value
        if hasattr(obj, "tolist"):
            return _to_json_safe(obj.tolist(), depth=depth + 1, flags=flags)
    if mod.startswith("pandas"):
        if name == "Timestamp":
            return obj.isoformat()
        if name == "Series":
            return {
                _series_key(k): _to_json_safe(v, depth=depth + 1, flags=flags)
                for k, v in obj.items()
            }
        if name == "DataFrame":
            return {
                "columns": [str(c) for c in obj.columns],
                "index": [_series_key(i) for i in obj.index],
                "data": _to_json_safe(
                    obj.to_numpy().tolist(), depth=depth + 1, flags=flags
                ),
            }
        if name.endswith("Index"):
            return [_series_key(i) for i in obj]
    if isinstance(obj, dict):
        return {
            str(k): _to_json_safe(v, depth=depth + 1, flags=flags)
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple, set, frozenset)):
        items = list(obj)
        return [_to_json_safe(v, depth=depth + 1, flags=flags) for v in items]
    return str(obj)


def _series_key(key) -> str:
    if isinstance(key, (dt.datetime, dt.date)):
        return key.isoformat()[:10] if isinstance(key, dt.date) else key.isoformat()
    if type(key).__module__.startswith("pandas") and type(key).__name__ == "Timestamp":
        return key.strftime("%Y-%m-%d")
    return str(key)


def _populate_workbench_env(sandbox_globals: dict, wb: dict) -> None:
    import numpy as np
    import pandas as pd

    _harden_numpy(np)
    _harden_pandas(pd)

    nav_series = {
        code: pd.Series(
            [pair[1] for pair in pairs],
            index=pd.to_datetime([pair[0] for pair in pairs]),
            name=code,
            dtype="float64",
        )
        for code, pairs in (wb.get("nav_series") or {}).items()
    }
    daily_returns = {
        code: pd.Series(
            [pair[1] for pair in pairs],
            index=pd.to_datetime([pair[0] for pair in pairs]),
            name=code,
            dtype="float64",
        )
        for code, pairs in (wb.get("daily_returns") or {}).items()
    }
    nav_df = pd.DataFrame(nav_series).sort_index() if nav_series else pd.DataFrame()
    returns_df = (
        pd.DataFrame(daily_returns).sort_index() if daily_returns else pd.DataFrame()
    )

    sandbox_globals.update(
        {
            "np": np,
            "pd": pd,
            "assets": wb.get("assets", []),
            "confirmed_target_weights": wb.get("confirmed_target_weights"),
            "budget": wb.get("budget"),
            "analysis": wb.get("analysis"),
            "fees_and_limits": wb.get("fees_and_limits"),
            "risk_free_rate": wb.get("risk_free_rate"),
            "as_of": wb.get("as_of"),
            "plan_status": wb.get("plan_status"),
            "market_data_status": wb.get("market_data_status"),
            "unavailable_assets": wb.get("unavailable_assets", {}),
            "nav_series": nav_series,
            "daily_returns": daily_returns,
            "nav_df": nav_df,
            "returns_df": returns_df,
        }
    )
    sandbox_globals["workbench"] = {
        k: sandbox_globals[k]
        for k in (
            "assets",
            "confirmed_target_weights",
            "budget",
            "analysis",
            "fees_and_limits",
            "risk_free_rate",
            "as_of",
            "plan_status",
            "market_data_status",
            "unavailable_assets",
            "nav_series",
            "daily_returns",
            "nav_df",
            "returns_df",
        )
    }


def main() -> int:
    real_stdout = sys.stdout
    real_stderr = sys.stderr
    payload = json.loads(sys.stdin.read())
    code = payload["code"]
    wb = payload.get("workbench_data")

    sandbox_globals: dict[str, object] = {
        "__builtins__": _sandbox_builtins(),
        "__name__": "__main__",
    }
    if wb is not None:
        _populate_workbench_env(sandbox_globals, wb)

    stdout_buf = _BoundedBuffer()
    stderr_buf = _BoundedBuffer()
    sys.stdout = stdout_buf
    sys.stderr = stderr_buf
    try:
        compiled = compile(code, "<analysis>", "exec")
        exec(compiled, sandbox_globals, sandbox_globals)
    except Exception as exc:
        tb = traceback.extract_tb(exc.__traceback__)
        lineno = next(
            (frame.lineno for frame in reversed(tb) if frame.filename == "<analysis>"),
            getattr(exc, "lineno", None),
        )
        envelope = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error_message": str(exc)[:400],
            "line": lineno,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "stdout_truncated": stdout_buf.truncated,
        }
    else:
        flags = {"non_finite_sanitized": False}
        has_result = "result" in sandbox_globals
        safe_result = (
            _to_json_safe(sandbox_globals["result"], flags=flags)
            if has_result
            else None
        )
        envelope = {
            "ok": True,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "stdout_truncated": stdout_buf.truncated,
            "has_result": has_result,
            "result": safe_result,
            "non_finite_sanitized": flags["non_finite_sanitized"],
        }
    finally:
        sys.stdout = real_stdout
        sys.stderr = real_stderr

    real_stdout.write(json.dumps(envelope, ensure_ascii=False, allow_nan=False))
    real_stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
