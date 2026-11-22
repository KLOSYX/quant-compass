from typing import Dict, List, Mapping, Sequence

import numpy as np
import pandas as pd
from fastapi import HTTPException

from core.validation import finite_number, non_negative_number


def validate_initial_holdings(
    initial_holdings: Mapping[str, object] | None,
    valid_columns: Sequence[str],
    *,
    field_name: str = "initial_holdings",
    universe_name: str = "current analysis universe",
) -> dict[str, float]:
    """Validate that initial holdings are finite, non-negative, and in-universe."""
    if initial_holdings is None:
        return {}
    if not isinstance(initial_holdings, Mapping):
        raise ValueError(f"{field_name} must be a mapping of asset code to amount")

    valid_set = set(valid_columns)
    parsed: dict[str, float] = {}
    unknown_assets: list[str] = []
    for raw_code, raw_value in initial_holdings.items():
        code = str(raw_code)
        amount = non_negative_number(raw_value, f"{field_name}.{code}")
        parsed[code] = amount
        if amount > 1e-12 and code not in valid_set:
            unknown_assets.append(code)

    if unknown_assets:
        raise ValueError(
            f"{field_name} contain assets outside the {universe_name}: "
            + ", ".join(sorted(unknown_assets))
        )
    return parsed


def normalize_weights(
    weights_dict: Dict[str, float],
    columns: List[str],
    *,
    include_risk_free: bool = True,
) -> pd.Series:
    parsed_weights = {
        str(code): finite_number(weight, f"weight {code}")
        for code, weight in weights_dict.items()
    }
    weights = pd.Series(parsed_weights, dtype=float).reindex(columns).fillna(0.0)
    weights = weights.clip(lower=0.0)
    if not include_risk_free and "RiskFree" in weights.index:
        weights["RiskFree"] = 0.0
    total = float(weights.sum())
    if total > 0:
        weights /= total
    return weights


def normalize_risky_weights(
    weights_dict: Dict[str, float], columns: List[str]
) -> pd.Series:
    risky_columns = [code for code in columns if code != "RiskFree"]
    return normalize_weights(weights_dict, risky_columns, include_risk_free=False)


def validate_weight_universe(
    weights_dict: Dict[str, float], columns: List[str]
) -> None:
    parsed = {
        code: finite_number(value, f"weight {code}")
        for code, value in weights_dict.items()
    }
    unknown_positive_assets = sorted(set(parsed) - set(columns))
    if unknown_positive_assets:
        raise HTTPException(
            status_code=400,
            detail=(
                "weights contain assets outside the current analysis universe: "
                + ", ".join(unknown_positive_assets)
            ),
        )

    if any(value < 0 for value in parsed.values()):
        raise HTTPException(status_code=400, detail="weights must be non-negative")
    available_positive_weight = sum(parsed.values())
    if available_positive_weight <= 1e-12:
        raise HTTPException(
            status_code=400,
            detail="weights must allocate positive weight to at least one available asset",
        )
    if abs(available_positive_weight - 1.0) > 1e-6:
        raise HTTPException(
            status_code=400,
            detail=f"weights must sum to 1 (received {available_positive_weight:.8f})",
        )


def decompose_selected_weights(
    weights_dict: Dict[str, float], columns: List[str]
) -> Dict[str, pd.Series | float]:
    validate_weight_universe(weights_dict, columns)
    full_weights = normalize_weights(weights_dict, columns)
    base_risk_free_ratio = float(full_weights.get("RiskFree", 0.0))
    base_non_riskfree_fund_ratio = float(
        full_weights.drop("RiskFree", errors="ignore").sum()
    )
    risky_weights = normalize_risky_weights(full_weights.to_dict(), columns)
    return {
        "full_weights": full_weights,
        "risky_weights": risky_weights,
        "base_non_riskfree_fund_ratio": base_non_riskfree_fund_ratio,
        # Deprecated compatibility alias. This bucket is defined by code
        # identity, not by an inferred economic risk classification.
        "base_risky_ratio": base_non_riskfree_fund_ratio,
        "base_risk_free_ratio": base_risk_free_ratio,
    }


def get_frontier_weight_bounds(columns: List[str]) -> tuple[tuple[float, float], ...]:
    # Long-only, unlevered targets. Concentration is reported, not capped by an
    # unconfirmed universal fund-count heuristic.
    return tuple((0.0, 1.0) for _ in columns)


def get_frontier_initial_guess(columns: List[str]) -> np.ndarray:
    if "RiskFree" in columns:
        guess = np.zeros(len(columns), dtype=float)
        guess[columns.index("RiskFree")] = 1.0
        return guess
    return np.full(len(columns), 1.0 / len(columns), dtype=float)


def get_max_return_weights(
    expected_returns: pd.Series, bounds: tuple[tuple[float, float], ...]
) -> np.ndarray:
    weights = np.zeros(len(expected_returns), dtype=float)
    remaining = 1.0
    ranked_indices = sorted(
        range(len(expected_returns)),
        key=lambda idx: float(expected_returns.iloc[idx]),
        reverse=True,
    )

    for idx in ranked_indices:
        lower, upper = bounds[idx]
        if remaining <= 0:
            break
        alloc = min(upper, remaining)
        weights[idx] = max(lower, alloc)
        remaining -= weights[idx]

    if remaining > 1e-12:
        for idx, (lower, upper) in enumerate(bounds):
            available = upper - weights[idx]
            if available <= 0:
                continue
            extra = min(available, remaining)
            weights[idx] += extra
            remaining -= extra
            if remaining <= 1e-12:
                break

    total = weights.sum()
    if total > 0:
        weights /= total
    return weights


def append_fee_warnings(
    warnings: List[str],
    fund_fees: Dict[str, float],
    *,
    apply_fund_fees_to_history: bool,
):
    has_nonzero_fee = any(abs(fee) > 1e-12 for fee in fund_fees.values())
    if not has_nonzero_fee:
        return
    if apply_fund_fees_to_history:
        warnings.append(
            "已按输入管理费对历史净值额外扣减。若使用的是公募基金单位净值，这通常会重复计入管理费。"
        )
    else:
        warnings.append(
            "历史回测默认不额外扣减管理费，因为基金单位净值通常已包含管理费影响。"
        )
