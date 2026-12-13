"""Isolated subprocess runner for agent statistical Python calculations."""

from __future__ import annotations

import builtins
import datetime as dt
import io
import json
import math
import os
import sys
import traceback
from decimal import Decimal
from fractions import Fraction

ALLOWED_IMPORTS = frozenset(
    "arch bisect cmath collections copy dataclasses datetime dateutil decimal enum "
    "fractions functools heapq itertools json math numbers numpy pandas random re "
    "scipy sklearn statistics statsmodels tabulate typing".split()
)

FORBIDDEN_SUBMODULE_PREFIXES = tuple(
    "arch.data numpy.ctypeslib numpy.distutils numpy.f2py numpy.lib.npyio "
    "numpy.testing pandas.io pandas.testing scipy.io sklearn.datasets "
    "statsmodels.datasets statsmodels.iolib".split()
)

MAX_CAPTURE_CHARS = 24_000
MAX_JSON_DEPTH = 16
MAX_RESULT_ELEMENTS = 2_000
MAX_STRING_LEN = 8_000
MAX_ENVELOPE_BYTES = 44 * 1024

_BLOCKED_AUDIT_EVENTS = frozenset(
    "_winapi.CreateProcess ftplib.connect http.client.connect http.client.putrequest "
    "imaplib.connect os.chmod os.chown os.exec os.fork os.forkpty os.link os.makedirs "
    "os.mkdir os.popen os.posix_spawn os.remove os.rename os.replace os.rmdir "
    "os.spawn os.symlink os.system os.truncate os.unlink os.utime poplib.connect "
    "pty.spawn shutil.chown shutil.copy shutil.copy2 shutil.copyfile shutil.copymode "
    "shutil.copystat shutil.copytree shutil.make_archive shutil.move shutil.rmtree "
    "smtplib.connect socket.__new__ socket.bind socket.connect "
    "socket.create_connection socket.getaddrinfo socket.gethostbyname "
    "subprocess.Popen telnetlib.connect tempfile.mkdtemp tempfile.mkstemp "
    "urllib.Request webbrowser.open winreg.CreateKey winreg.DeleteKey "
    "winreg.DeleteValue winreg.OpenKey winreg.SetValue".split()
)


class _ResultTooLargeError(ValueError):
    """Raised when the assigned `result` exceeds element or byte budgets."""


class _DisabledNamespace:
    def __getattr__(self, name: str):
        raise PermissionError(
            f"Access to {name!r} is disabled in the analysis sandbox."
        )


def _io_disabled(*_args, **_kwargs):
    raise PermissionError("File and network I/O is disabled in the analysis sandbox.")


def _harden_numpy(np_mod) -> None:
    for attr in "load save savez savez_compressed loadtxt savetxt genfromtxt fromfile memmap".split():
        if hasattr(np_mod, attr):
            setattr(np_mod, attr, _io_disabled)
    if hasattr(np_mod, "ctypeslib"):
        setattr(np_mod, "ctypeslib", _DisabledNamespace())
    lib_mod = getattr(np_mod, "lib", None)
    npyio_mod = getattr(lib_mod, "npyio", None) if lib_mod is not None else None
    if npyio_mod is not None:
        for attr in ("DataSource", "load", "save", "loadtxt", "savetxt", "genfromtxt"):
            if hasattr(npyio_mod, attr):
                setattr(npyio_mod, attr, _io_disabled)


def _harden_pandas(pd_mod) -> None:
    readers = (
        "read_csv read_excel read_json read_sql read_sql_query read_sql_table "
        "read_parquet read_pickle read_html read_clipboard read_fwf read_feather "
        "read_orc read_sas read_spss read_stata read_xml HDFStore"
    ).split()
    for attr in readers:
        if hasattr(pd_mod, attr):
            setattr(pd_mod, attr, _io_disabled)
    if hasattr(pd_mod, "io"):
        setattr(pd_mod, "io", _DisabledNamespace())

    writers = (
        "to_pickle to_parquet to_sql to_excel to_hdf to_feather to_stata to_xml".split()
    )
    for cls in (pd_mod.DataFrame, pd_mod.Series):
        for writer in writers:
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


def _is_forbidden_submodule(name: str) -> bool:
    return any(
        name == prefix or name.startswith(prefix + ".")
        for prefix in FORBIDDEN_SUBMODULE_PREFIXES
    )


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError("Relative imports are disabled in the analysis sandbox.")
    root = name.split(".", 1)[0]
    if root not in ALLOWED_IMPORTS:
        raise ImportError(f"Module {root!r} is not permitted in the analysis sandbox.")
    if _is_forbidden_submodule(name):
        raise ImportError(f"Submodule {name!r} is disabled in the analysis sandbox.")
    if fromlist:
        for item in fromlist:
            candidate = f"{name}.{item}"
            if _is_forbidden_submodule(candidate):
                raise ImportError(
                    f"Submodule {candidate!r} is disabled in the analysis sandbox."
                )
    module = builtins.__import__(name, globals, locals, fromlist, level)
    if root == "numpy":
        _harden_numpy(sys.modules.get("numpy", module))
    elif root == "pandas":
        _harden_pandas(sys.modules.get("pandas", module))
    return module


def _sandbox_builtins() -> dict[str, object]:
    safe_names = (
        "abs all any ascii bin bool bytearray bytes callable chr complex dict divmod "
        "enumerate filter float format frozenset hash hex int isinstance issubclass "
        "iter len list map max min next object oct ord pow print range repr reversed "
        "round set slice sorted str sum tuple zip ArithmeticError AssertionError "
        "AttributeError Exception FloatingPointError IndexError KeyError LookupError "
        "NotImplementedError OverflowError PermissionError RuntimeError StopIteration "
        "TypeError ValueError ZeroDivisionError"
    ).split()
    allowed = {name: getattr(builtins, name) for name in safe_names}
    allowed["type"] = _safe_type
    allowed["__import__"] = _safe_import
    return allowed


def _python_lib_roots() -> tuple[str, ...]:
    candidates = [
        os.path.join(prefix, sub)
        for prefix in {
            sys.prefix,
            sys.base_prefix,
            sys.exec_prefix,
            sys.base_exec_prefix,
        }
        if prefix
        for sub in ("Lib", "lib", "DLLs", "Scripts")
    ]
    roots: list[str] = []
    for path in [*candidates, *sys.path]:
        if not path:
            continue
        real = os.path.realpath(path)
        if os.path.isdir(real) and real not in roots:
            roots.append(real)
    return tuple(roots)


def _is_under_roots(path: str, roots: tuple[str, ...]) -> bool:
    real = os.path.realpath(path)
    for root in roots:
        try:
            if os.path.commonpath([real, root]) == root:
                return True
        except ValueError:
            continue
    return False


def _install_audit_hook(allowed_read_roots: tuple[str, ...]) -> None:
    write_flags = (
        getattr(os, "O_WRONLY", 0)
        | getattr(os, "O_RDWR", 0)
        | getattr(os, "O_APPEND", 0)
        | getattr(os, "O_CREAT", 0)
        | getattr(os, "O_TRUNC", 0)
    )
    devnull = os.path.realpath(os.devnull)

    def _audit(event: str, args: tuple) -> None:
        if event in _BLOCKED_AUDIT_EVENTS:
            raise PermissionError(
                f"Operation {event!r} is disabled in the analysis sandbox."
            )
        if event == "open":
            path_arg = args[0] if len(args) > 0 else None
            mode_arg = args[1] if len(args) > 1 else None
            flags_arg = args[2] if len(args) > 2 else None
            if isinstance(path_arg, int):
                return
            if not isinstance(path_arg, (str, bytes)):
                raise PermissionError("Unsupported path type in open().")
            if mode_arg is not None and mode_arg not in {"r", "rb", "rt", "U"}:
                raise PermissionError(
                    "Writing or modifying files is disabled in the analysis sandbox."
                )
            if isinstance(flags_arg, int) and (flags_arg & write_flags) != 0:
                raise PermissionError(
                    "Writing or modifying files is disabled in the analysis sandbox."
                )
            decoded = os.fsdecode(path_arg)
            real = os.path.realpath(decoded)
            if real != devnull and not _is_under_roots(real, allowed_read_roots):
                raise PermissionError(
                    "Reading files outside Python runtime libraries is disabled."
                )
        elif event in {"os.listdir", "os.scandir"}:
            path_arg = args[0] if args else None
            if isinstance(path_arg, (str, bytes)):
                decoded = os.fsdecode(path_arg)
                if not _is_under_roots(decoded, allowed_read_roots):
                    raise PermissionError(
                        "Directory listing outside Python runtime libraries is disabled."
                    )
        elif event == "ctypes.dlopen":
            lib_arg = args[0] if args else None
            if isinstance(lib_arg, (str, bytes)):
                decoded = os.fsdecode(lib_arg)
                if (os.sep in decoded or "/" in decoded) and not _is_under_roots(
                    decoded, allowed_read_roots
                ):
                    raise PermissionError(
                        "Loading shared libraries outside Python runtime is disabled."
                    )

    sys.addaudithook(_audit)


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


def _series_key(key) -> str:
    if isinstance(key, (dt.datetime, dt.date)):
        return key.isoformat()[:10] if isinstance(key, dt.date) else key.isoformat()
    if type(key).__module__.startswith("pandas") and type(key).__name__ == "Timestamp":
        return key.strftime("%Y-%m-%d")
    return str(key)[:120]


def _to_json_safe(obj, *, depth: int = 0, state: dict | None = None):
    if state is None:
        state = {"non_finite_sanitized": False, "elements": 0}
    state["elements"] += 1
    if state["elements"] > MAX_RESULT_ELEMENTS:
        raise _ResultTooLargeError(
            f"The computed `result` exceeds {MAX_RESULT_ELEMENTS} elements. Return a concise summary."
        )
    if depth > MAX_JSON_DEPTH:
        return str(obj)[:MAX_STRING_LEN]
    if obj is None or isinstance(obj, (bool, int)):
        return obj
    if isinstance(obj, str):
        if len(obj) > MAX_STRING_LEN:
            raise _ResultTooLargeError(
                "A string in `result` exceeds the output limit. Return a concise summary."
            )
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            state["non_finite_sanitized"] = True
            return None
        return obj
    if isinstance(obj, (Decimal, Fraction)):
        value = float(obj)
        if not math.isfinite(value):
            state["non_finite_sanitized"] = True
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
                state["non_finite_sanitized"] = True
                return None
            return value
        if (
            hasattr(obj, "size")
            and isinstance(obj.size, int)
            and obj.size > MAX_RESULT_ELEMENTS
        ):
            raise _ResultTooLargeError(
                f"The computed array exceeds {MAX_RESULT_ELEMENTS} elements. Return summary statistics."
            )
        if hasattr(obj, "tolist"):
            return _to_json_safe(obj.tolist(), depth=depth + 1, state=state)
    if mod.startswith("pandas"):
        if name == "Timestamp":
            return obj.isoformat()
        if name == "Series":
            if len(obj) > MAX_RESULT_ELEMENTS:
                raise _ResultTooLargeError(
                    f"The computed Series exceeds {MAX_RESULT_ELEMENTS} elements. Return summary statistics."
                )
            return {
                _series_key(k): _to_json_safe(v, depth=depth + 1, state=state)
                for k, v in obj.items()
            }
        if name == "DataFrame":
            if obj.size > MAX_RESULT_ELEMENTS:
                raise _ResultTooLargeError(
                    f"The computed DataFrame exceeds {MAX_RESULT_ELEMENTS} cells. Return summary statistics."
                )
            return {
                "columns": [str(c)[:120] for c in obj.columns],
                "index": [_series_key(i) for i in obj.index],
                "data": _to_json_safe(
                    obj.to_numpy().tolist(), depth=depth + 1, state=state
                ),
            }
        if name.endswith("Index"):
            if len(obj) > MAX_RESULT_ELEMENTS:
                raise _ResultTooLargeError(
                    f"The computed Index exceeds {MAX_RESULT_ELEMENTS} elements."
                )
            return [_series_key(i) for i in obj]
    if isinstance(obj, dict):
        if len(obj) > MAX_RESULT_ELEMENTS:
            raise _ResultTooLargeError(
                f"The computed dict exceeds {MAX_RESULT_ELEMENTS} entries."
            )
        return {
            str(k)[:120]: _to_json_safe(v, depth=depth + 1, state=state)
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple, set, frozenset)):
        items = list(obj)
        if len(items) > MAX_RESULT_ELEMENTS:
            raise _ResultTooLargeError(
                f"The computed sequence exceeds {MAX_RESULT_ELEMENTS} items."
            )
        return [_to_json_safe(v, depth=depth + 1, state=state) for v in items]
    text = str(obj)
    if len(text) > MAX_STRING_LEN:
        raise _ResultTooLargeError(
            "The computed `result` string representation exceeds the output limit."
        )
    return text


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


def _preimport_allowed(roots: list[str]) -> None:
    for mod_name in roots:
        if mod_name in ALLOWED_IMPORTS:
            _safe_import(mod_name)


def _encode_envelope(envelope: dict) -> str:
    encoded = json.dumps(envelope, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode("utf-8")) > MAX_ENVELOPE_BYTES:
        raise _ResultTooLargeError(
            "The analysis output exceeds the size limit. Return a more concise summary."
        )
    return encoded


def main() -> int:
    real_stdout = sys.stdout
    real_stderr = sys.stderr
    payload = json.loads(sys.stdin.read())
    code = payload["code"]
    wb = payload.get("workbench_data")
    requested_imports = payload.get("packages_used") or []

    allowed_read_roots = _python_lib_roots()
    sandbox_globals: dict[str, object] = {
        "__builtins__": _sandbox_builtins(),
        "__name__": "__main__",
    }
    if wb is not None:
        _populate_workbench_env(sandbox_globals, wb)
    _preimport_allowed(requested_imports)

    stdout_buf = _BoundedBuffer()
    stderr_buf = _BoundedBuffer()
    sys.stdout = stdout_buf
    sys.stderr = stderr_buf
    try:
        _install_audit_hook(allowed_read_roots)
        compiled = compile(code, "<analysis>", "exec")
        exec(compiled, sandbox_globals, sandbox_globals)

        state = {"non_finite_sanitized": False, "elements": 0}
        has_result = "result" in sandbox_globals
        safe_result = (
            _to_json_safe(sandbox_globals["result"], state=state)
            if has_result
            else None
        )
        encoded = _encode_envelope(
            {
                "ok": True,
                "stdout": stdout_buf.getvalue(),
                "stderr": stderr_buf.getvalue(),
                "stdout_truncated": stdout_buf.truncated,
                "has_result": has_result,
                "result": safe_result,
                "non_finite_sanitized": state["non_finite_sanitized"],
            }
        )
    except _ResultTooLargeError as exc:
        raw_stdout = stdout_buf.getvalue()
        encoded = json.dumps(
            {
                "ok": False,
                "error_type": "RESULT_TOO_LARGE",
                "error_message": str(exc)[:400],
                "line": None,
                "stdout": raw_stdout[:2000],
                "stderr": "",
                "stdout_truncated": stdout_buf.truncated or len(raw_stdout) > 2000,
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    except Exception as exc:
        tb = traceback.extract_tb(exc.__traceback__)
        lineno = next(
            (frame.lineno for frame in reversed(tb) if frame.filename == "<analysis>"),
            getattr(exc, "lineno", None),
        )
        raw_stdout = stdout_buf.getvalue()
        encoded = json.dumps(
            {
                "ok": False,
                "error_type": type(exc).__name__,
                "error_message": str(exc)[:400],
                "line": lineno,
                "stdout": raw_stdout[:4000],
                "stderr": stderr_buf.getvalue()[:1000],
                "stdout_truncated": stdout_buf.truncated or len(raw_stdout) > 4000,
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    finally:
        sys.stdout = real_stdout
        sys.stderr = real_stderr

    real_stdout.write(encoded)
    real_stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
