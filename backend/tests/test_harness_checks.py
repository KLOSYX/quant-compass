import json
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[2] / "scripts/check_repo_hygiene.py"
TRANSLATIONS = "frontend/src/i18n/translations.js"


def write_file(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def run_git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    run_git(tmp_path, "init", "--quiet")
    write_file(
        tmp_path, "scripts/ratchet_limits.json", json.dumps({"backend/core/hot.py": 2})
    )
    write_file(tmp_path, "backend/core/hot.py", "import json\nimport pathlib\n")
    write_file(tmp_path, "AGENTS.md", "# Repository guidelines\n")
    write_file(tmp_path, "CLAUDE.md", "Follow [AGENTS.md](AGENTS.md).\n")
    write_file(
        tmp_path,
        TRANSLATIONS,
        r"""export const translations = {
            zh: { home: "brace } and //", /* en: { fake: 'key' } */ 'hyphen-key': '值' },
            en: { "hyphen-key": "escaped \"quote\" and /*", home: 'Home', },
        };""",
    )
    return tmp_path


def run_checker(repo, *args):
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo-root", str(repo), *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def assert_failure(repo, message, *args):
    result = run_checker(repo, *args)
    assert result.returncode == 1, result.stdout + result.stderr
    assert message in result.stdout


def test_clean_fixture_passes_all_checks(repo):
    write_file(repo, "CLAUDE.md", "See AGENTS.md.\n" + "\n" * 24)
    write_file(repo, "frontend/src/panel.test.js", "// test\n" * 601)
    write_file(repo, "backend/core/new.py", "# at the limit\n" * 600)
    write_file(repo, "backend/untracked.egg-info/PKG-INFO", "Untracked metadata\n")
    result = run_checker(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("PASS [") == 5


def test_ratchet_rejects_growth(repo):
    write_file(repo, "backend/core/hot.py", "# extra line\n" * 3)
    assert_failure(repo, "backend/core/hot.py: 3 lines exceed its ratchet limit of 2")


@pytest.mark.parametrize(
    "name", ["backend/core/new.py", "backend/api/new.py", "frontend/src/new.jsx"]
)
def test_default_limit_rejects_large_new_sources(repo, name):
    write_file(repo, name, "\n" * 601)
    assert_failure(repo, f"{name}: 601 lines exceed the default limit of 600")


@pytest.mark.parametrize(
    ("statement", "module"),
    [
        ("import pathlib, fastapi as web", "fastapi"),
        ("from starlette.responses import Response", "starlette.responses"),
        ("from api.routes import router", "api.routes"),
        ("import backend.api.routes", "backend.api.routes"),
        ("from backend import api as web", "api"),
        ("from .. import api as web", "api"),
        ("from ..api import models", "api"),
    ],
)
def test_core_rejects_web_imports(repo, statement, module):
    write_file(repo, "backend/core/web.py", f"if True:\n    {statement}\n")
    assert_failure(repo, f"backend/core/web.py:2: forbidden core import {module!r}")


@pytest.mark.parametrize(
    "term", ["optimized_kelly", "DEFAULT_KELLY_FRACTION", "legacy_linear"]
)
def test_ssot_rejects_retired_strategies(repo, term):
    write_file(repo, "CLAUDE.md", f"See AGENTS.md.\n{term}\n")
    assert_failure(repo, f"contains retired strategy term {term!r}")


def test_ssot_rejects_long_copy(repo):
    write_file(repo, "CLAUDE.md", "See AGENTS.md.\n" + "# Duplicate guidance\n" * 25)
    assert_failure(repo, "CLAUDE.md: 26 lines exceed the 25-line limit")


def test_ssot_requires_agents_reference(repo):
    write_file(repo, "CLAUDE.md", "See OLD_AGENTS.md.\n")
    assert_failure(repo, "CLAUDE.md: missing AGENTS.md reference")


def test_i18n_rejects_keys_missing_from_either_locale(repo):
    write_file(
        repo,
        TRANSLATIONS,
        "export const translations = { zh: { a: 'A' }, en: { b: 'B' } };",
    )
    result = run_checker(repo)
    assert result.returncode == 1
    assert "en is missing keys: a" in result.stdout
    assert "zh is missing keys: b" in result.stdout


def test_i18n_rejects_duplicate_keys(repo):
    write_file(
        repo,
        TRANSLATIONS,
        "export const translations = { zh: { a: 'A', 'a': 'B' }, en: { a: 'A' } };",
    )
    assert_failure(repo, "'a' is duplicated")


def test_i18n_rejects_unsupported_syntax(repo):
    write_file(
        repo, TRANSLATIONS, "export const translations = { zh: { ...keys }, en: {} };"
    )
    assert_failure(repo, "Use static locale objects with string values")


def test_artifact_check_rejects_tracked_metadata(repo):
    path = "backend/generated space.egg-info/PKG-INFO"
    write_file(repo, path, "Generated metadata\n")
    run_git(repo, "add", "--force", "--", path)
    assert_failure(repo, f"{path}: tracked generated metadata")


def test_artifact_check_rejects_nested_backend_even_when_git_scan_is_skipped(repo):
    (repo / "backend/backend").mkdir()
    assert_failure(
        repo,
        "backend/backend/: forbidden nested backend directory",
        "--skip-tracked-artifacts",
    )


def test_skip_flags_only_skip_the_named_checks(repo):
    (repo / "CLAUDE.md").unlink()
    path = "backend/generated.egg-info/PKG-INFO"
    write_file(repo, path, "Generated metadata\n")
    run_git(repo, "add", "--force", "--", path)
    result = run_checker(repo, "--skip-ssot", "--skip-tracked-artifacts")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[Instruction source]" not in result.stdout
    assert result.stdout.count("PASS [") == 4
