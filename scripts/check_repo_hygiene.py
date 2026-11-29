"""Run the repository's deterministic checks using the Python standard library."""

import argparse
import ast
import json
import os
import re
import subprocess
from pathlib import Path

DEFAULT_LINE_LIMIT = 600
SOURCE_ROOTS = ("backend/core", "backend/api", "frontend/src")
SOURCE_SUFFIXES = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".css",
    ".scss",
    ".sass",
    ".less",
    ".svg",
}
FORBIDDEN_CORE_IMPORTS = {"api", "fastapi", "starlette"}
RETIRED_STRATEGIES = ("optimized_kelly", "DEFAULT_KELLY_FRACTION", "legacy_linear")
TRANSLATIONS = "frontend/src/i18n/translations.js"


def read_text(path):
    return path.read_text(encoding="utf-8-sig")


def check_line_limits(root):
    limits = json.loads(read_text(root / "scripts/ratchet_limits.json"))
    if not isinstance(limits, dict) or not all(
        type(limit) is int and limit > 0 for limit in limits.values()
    ):
        raise ValueError(
            "scripts/ratchet_limits.json must map paths to positive integer limits"
        )

    for name, limit in sorted(limits.items()):
        path = root / name
        if not path.is_file():
            yield f"{name}: ratchet entry has no file. Update the entry when moving or deleting it."
            continue
        lines = len(read_text(path).splitlines())
        if lines > limit:
            yield f"{name}: {lines} lines exceed its ratchet limit of {limit}. Extract code from this file."

    for directory in SOURCE_ROOTS:
        for path in sorted((root / directory).rglob("*")):
            if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
                continue
            name = path.relative_to(root)
            if (
                name.as_posix() in limits
                or {"tests", "__tests__"}.intersection(name.parts)
                or path.name.startswith("test_")
                or path.stem.endswith(("_test", ".test", ".spec"))
                or path.name in {"conftest.py", "setupTests.js", "setupTests.ts"}
            ):
                continue
            lines = len(read_text(path).splitlines())
            if lines > DEFAULT_LINE_LIMIT:
                yield f"{name.as_posix()}: {lines} lines exceed the default limit of {DEFAULT_LINE_LIMIT}. Split this source file."


def check_core_imports(root):
    for path in sorted((root / "backend/core").rglob("*.py")):
        name = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(read_text(path), filename=name)
        except SyntaxError as error:
            yield f"{name}:{error.lineno}: cannot check imports: {error.msg}. Fix the Python syntax."
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module] if node.module else []
                if node.module in (None, "backend"):
                    modules.extend(
                        alias.name for alias in node.names if alias.name == "api"
                    )
            else:
                continue
            for module in modules:
                if (
                    module.removeprefix("backend.").split(".")[0]
                    in FORBIDDEN_CORE_IMPORTS
                ):
                    yield f"{name}:{node.lineno}: forbidden core import {module!r}. Move the web dependency into backend/api."


def check_ssot(root):
    contents = read_text(root / "CLAUDE.md")
    lines = len(contents.splitlines())
    if lines > 25:
        yield f"CLAUDE.md: {lines} lines exceed the 25-line limit. Keep a short pointer to AGENTS.md."
    if not re.search(r"(?<![\w.-])AGENTS\.md(?![\w-]|\.\w)", contents):
        yield "CLAUDE.md: missing AGENTS.md reference. Link to the canonical instructions."
    for term in RETIRED_STRATEGIES:
        if term.casefold() in contents.casefold():
            yield f"CLAUDE.md: contains retired strategy term {term!r}. Remove the stale guidance."


# Tokenize the static object literal without evaluating JavaScript. Consume strings
# and comments as whole tokens so their punctuation never affects object parsing.
JS_TOKEN = re.compile(
    r"(?P<trivia>\s+|//[^\r\n]*|/\*[\s\S]*?\*/)"
    r"|(?P<string>\"(?:\\(?:\r\n|[\s\S])|[^\"\\\r\n])*\"|'(?:\\(?:\r\n|[\s\S])|[^'\\\r\n])*')"
    r"|(?P<identifier>[A-Za-z_$][\w$]*)|(?P<punctuation>[{}:,=;])|(?P<invalid>[\s\S])"
)


def translation_keys(source):
    tokens = iter(
        match for match in JS_TOKEN.finditer(source) if match.lastgroup != "trivia"
    )
    token = next(tokens, None)

    def fail(expected):
        line = source.count("\n", 0, token.start() if token else len(source)) + 1
        actual = repr(token.group()) if token else "end of file"
        raise ValueError(
            f"{TRANSLATIONS}:{line}: expected {expected}, found {actual}. Use static locale objects with string values."
        )

    def accept(value):
        nonlocal token
        if token is None or token.group() != value:
            return False
        token = next(tokens, None)
        return True

    def expect(value):
        if not accept(value):
            fail(repr(value))

    def read_key():
        nonlocal token
        if token and token.lastgroup == "identifier":
            key = token.group()
        elif token and token.lastgroup == "string" and "\\" not in token.group():
            key = token.group()[1:-1]
        else:
            fail("an identifier or an unescaped quoted key")
        token = next(tokens, None)
        return key

    for value in ("export", "const", "translations", "=", "{"):
        expect(value)
    locales = {}
    while not accept("}"):
        locale = read_key()
        if locale in locales:
            fail(f"a unique locale ({locale!r} is duplicated)")
        expect(":")
        expect("{")
        keys = set()
        while not accept("}"):
            key = read_key()
            if key in keys:
                fail(f"a unique {locale} key ({key!r} is duplicated)")
            keys.add(key)
            expect(":")
            if token is None or token.lastgroup != "string":
                fail("a translation string")
            token = next(tokens, None)
            if not accept(","):
                expect("}")
                break
        locales[locale] = keys
        if not accept(","):
            expect("}")
            break
    accept(";")
    if token is not None:
        fail("end of file")
    return locales


def check_translations(root):
    locales = translation_keys(read_text(root / TRANSLATIONS))
    missing_locales = {"en", "zh"} - locales.keys()
    if missing_locales:
        yield f"{TRANSLATIONS}: missing locale objects: {', '.join(sorted(missing_locales))}. Add the dictionaries."
        return
    for locale, other in (("en", "zh"), ("zh", "en")):
        missing_keys = locales[other] - locales[locale]
        if missing_keys:
            yield f"{TRANSLATIONS}: {locale} is missing keys: {', '.join(sorted(missing_keys))}. Add the corresponding translations."


def check_artifacts(root, *, skip_tracked):
    if (root / "backend/backend").is_dir():
        yield "backend/backend/: forbidden nested backend directory. Move or remove the misplaced files."
    if skip_tracked:
        return

    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=False
    )
    if result.returncode:
        yield f"git ls-files failed: {os.fsdecode(result.stderr).strip()}. Run inside a Git worktree."
        return
    for filename in os.fsdecode(result.stdout).split("\0"):
        if any(part.endswith(".egg-info") for part in filename.split("/")[:-1]):
            yield f"{filename}: tracked generated metadata. Remove it from the Git index with git rm --cached."


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument(
        "--skip-ssot", action="store_true", help="skip the CLAUDE.md check"
    )
    parser.add_argument(
        "--skip-tracked-artifacts", action="store_true", help="skip the Git index check"
    )
    args = parser.parse_args(argv)
    root = args.repo_root.resolve()
    checks = [
        ("Line limits", check_line_limits(root)),
        ("Core imports", check_core_imports(root)),
        ("i18n parity", check_translations(root)),
        ("Artifacts", check_artifacts(root, skip_tracked=args.skip_tracked_artifacts)),
    ]
    if not args.skip_ssot:
        checks.append(("Instruction source", check_ssot(root)))

    failures = 0
    for label, errors in checks:
        try:
            messages = list(errors)
        except (OSError, ValueError) as error:
            messages = [str(error)]
        if messages:
            failures += len(messages)
            for message in messages:
                print(f"FAIL [{label}] {message}")
        else:
            print(f"PASS [{label}]")
    if failures:
        print(f"Repository hygiene failed with {failures} issue(s).")
        return 1
    print("Repository hygiene passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
