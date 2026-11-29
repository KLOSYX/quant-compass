#!/usr/bin/env bash
set -euo pipefail

with_e2e=false
case "${1-}" in
    --with-e2e) with_e2e=true; shift ;;
esac
if (( $# )); then
    printf 'Usage: %s [--with-e2e]\n' "$0" >&2
    exit 2
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

printf '\n== Repository hygiene ==\n'
if command -v python >/dev/null 2>&1; then
    python scripts/check_repo_hygiene.py
else
    python3 scripts/check_repo_hygiene.py
fi

printf '\n== Ruff lint and format ==\n'
if command -v ruff >/dev/null 2>&1; then
    ruff_command=(ruff)
else
    ruff_command=(uv tool run --from 'ruff==0.14.10' ruff)
fi
"${ruff_command[@]}" check --isolated --select E4,E7,E9,F backend/ scripts/ e2e/
"${ruff_command[@]}" format --isolated --check backend/ scripts/ e2e/

printf '\n== Backend pytest ==\n'
(cd backend && uv run --extra test python -m pytest tests)

printf '\n== Frontend Jest ==\n'
# Use CRA's source globs without the absolute prefix, which can misbehave in Git Bash on Windows.
(cd frontend && CI=true npm test -- --watchAll=false --testMatch \
    '**/src/**/__tests__/**/*.{js,jsx,ts,tsx}' '**/src/**/*.{spec,test}.{js,jsx,ts,tsx}')

printf '\n== Frontend production build ==\n'
(cd frontend && npm run build)

if "$with_e2e"; then
    printf '\n== Chromium E2E ==\n'
    uv run --project backend --locked --extra test --extra e2e python -m pytest e2e/test_golden_journeys.py
fi
