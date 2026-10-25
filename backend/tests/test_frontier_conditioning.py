from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from core.frontier import _solve_minimum_variance, calculate_efficient_frontier


def mixed_returns(seed):
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        rng.normal(size=(36, 14)) * np.geomspace(0.00002, 0.08, 14)
        + np.linspace(0.001, 0.015, 14)
    )


def test_mixed_money_bond_equity_frontier_retains_multiple_certified_points():
    returns = mixed_returns(36)
    nav = pd.concat(
        [pd.DataFrame([np.ones(14)]), (1 + returns).cumprod()], ignore_index=True
    )
    points = calculate_efficient_frontier(nav, {})
    assert len(points) == 20
    for point in points:
        assert not point.get("solver_fallback_used")
        assert point["solver_optimality_gap"] <= 1e-7
        assert sum(point["weights"].values()) == pytest.approx(1)
        assert min(point["weights"].values()) >= 0
    assert points[-1]["return"] > points[0]["return"]


def test_diagonal_minimum_variance_matches_inverse_variance_solution():
    variances = np.geomspace(1e-8, 0.01, 14)
    solution = _solve_minimum_variance(np.diag(variances), initial=np.ones(14) / 14)
    assert solution is not None
    weights, gap = solution
    optimum = 1 / variances
    optimum /= optimum.sum()
    # The existing gap tolerance is an objective guarantee, not a guarantee
    # of close individual weights along nearly flat low-variance directions.
    scale = variances.mean()
    assert (
        weights @ np.diag(variances) @ weights - optimum @ np.diag(variances) @ optimum
    ) / scale <= 1e-7
    assert gap <= 1e-7


def test_retries_are_bounded_and_never_accept_uncertified_solver_success(monkeypatch):
    attempts = []

    def unfinished_solver(*args, **kwargs):
        attempts.append(np.asarray(args[1]).copy())
        return SimpleNamespace(success=True, x=np.array([1.0, 0.0]))

    monkeypatch.setattr("core.frontier.minimize", unfinished_solver)
    result = _solve_minimum_variance(np.diag([4.0, 1.0]), initial=[0.5, 0.5])
    assert result is None
    assert len(attempts) == 3
    np.testing.assert_allclose(attempts[1], [1.0, 0.0])
