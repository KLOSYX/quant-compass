# Offline Chromium journeys

Install the frontend dependencies and the Chromium version from the backend lockfile once:

```sh
npm --prefix frontend ci
uv run --project backend --locked --extra test --extra e2e python -m playwright install chromium
```

Run the full gate from the repository root with `pwsh -NoProfile -File scripts/verify.ps1 -WithE2E` on Windows or `bash scripts/verify.sh --with-e2e` on Bash. To rerun the journeys after a build:

```sh
uv run --project backend --locked --extra test --extra e2e python -m pytest e2e/test_golden_journeys.py
```

The fixture serves the current `frontend/build` and the real FastAPI app on an ephemeral loopback port. It replaces fund catalogue and NAV provider reads with fixed daily equity, bond and money-market series. Production code still aligns and analyses the history, selects candidates, runs backtests and generates advice. The tests use a separate temporary audit DB and a fresh Chromium context for each journey. Browser requests stay on loopback. The optional remote font stylesheet is served empty in the context so the application uses its system font fallback.

On failure, inspect the screenshot, Playwright trace and API diagnostics in the test's pytest temporary directory. CI uploads this directory for failed runs.

At baseline `e5c1bd6`, E1 detects a missing transaction-fee total in the monthly advice. E4 detects missing transaction-fee totals and post-trade weights in both report languages. These are failing acceptance checks.
