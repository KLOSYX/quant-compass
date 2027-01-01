"""Core constants, errors, validation, asset classification, and immutable domain contracts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date, datetime
from enum import Enum
import hashlib
import json
import math
from typing import Any, Literal

import numpy as np
import pandas as pd

# --- Configuration constants ---
DEFAULT_STRATEGY_MODE = "fixed_weight"
VALID_STRATEGY_MODES = {DEFAULT_STRATEGY_MODE}
DEFAULT_ESTIMATION_WINDOW = 36
DEFAULT_CVAR_CONFIDENCE = 0.95
DEFAULT_CVAR_LIMIT = 0.08
DEFAULT_MAX_DRAWDOWN_LIMIT = 0.20
DEFAULT_RISK_HORIZON_DAYS = 21
MIN_CVAR_TAIL_OBSERVATIONS = 5
MIN_SORTINO_DOWNSIDE_OBSERVATIONS = 3
MIN_WALK_FORWARD_EVALUATION_MONTHS = 24
MIN_COVARIANCE_ABLATION_SEGMENT_MONTHS = 12
COVARIANCE_SHRINKAGE = 0.20
DEFAULT_APPLY_FUND_FEES_TO_HISTORY = False
MIN_WALK_FORWARD_TRAIN_MONTHS = 24
DEFAULT_REBALANCE_BAND = 0.02

# --- Asset classification ---
ASSET_CATEGORIES = (
    "equity",
    "bond",
    "commodity",
    "gold",
    "money_market",
    "cash_equivalent",
    "other",
)
DEFAULT_ASSET_CATEGORY = "other"
RISK_ASSET_CATEGORIES = frozenset({"equity", "bond", "commodity", "gold", "other"})
NO_OBSERVATIONS_AT_CUTOFF = "no_observations_at_cutoff"

ReturnQualityStatus = Literal["verified", "reconciled", "partial", "unsupported"]
AvailabilityQuality = Literal["observed", "inferred"]
DistributionPolicy = Literal["cash", "reinvest"]
CorporateActionKind = Literal["cash_distribution", "split"]
LimitBasis = Literal["gross_cash_out", "net_asset_add"]


# --- Domain errors ---
class DomainError(Exception):
    """Base class for expected domain failures."""


class InvalidInputError(DomainError, ValueError):
    """Inputs cannot be used to compute the requested result."""


class FundListUnavailableError(DomainError):
    """The fund directory could not be initialized."""


class FundNavUnavailableError(DomainError):
    """The requested fund's NAV could not be retrieved or processed."""


# --- Numeric validation ---
def finite_number(value: Any, name: str) -> float:
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} must be a finite number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be finite")
    return parsed


def non_negative_number(value: Any, name: str, *, epsilon: float = 1e-9) -> float:
    parsed = finite_number(value, name)
    if parsed < -epsilon:
        raise ValueError(f"{name} must be non-negative")
    return max(0.0, parsed)


def unit_interval_number(value: Any, name: str, *, include_one: bool = True) -> float:
    parsed = finite_number(value, name)
    if parsed < 0.0 or (parsed > 1.0 if include_one else parsed >= 1.0):
        raise ValueError(
            f"{name} must be within {'[0, 1]' if include_one else '[0, 1)'}"
        )
    return parsed


def validate_finite_mapping(
    values: Mapping[str, object] | None,
    name: str,
    *,
    non_negative: bool = False,
) -> dict[str, float]:
    parser = non_negative_number if non_negative else finite_number
    return {str(k): parser(v, f"{name} {k}") for k, v in (values or {}).items()}


# --- Classification helpers ---
def normalize_asset_categories(
    fund_codes: Sequence[str], asset_categories: Mapping[str, str] | None
) -> dict[str, str]:
    codes = list(dict.fromkeys(fund_codes))
    supplied = asset_categories or {}
    unknown = sorted(set(supplied) - set(codes))
    if unknown:
        raise ValueError(
            "asset_categories contain assets outside the current analysis universe: "
            + ", ".join(unknown)
        )
    normalized = {}
    for code in codes:
        default = "cash_equivalent" if code == "RiskFree" else DEFAULT_ASSET_CATEGORY
        category = str(supplied.get(code, default)).strip()
        if category not in ASSET_CATEGORIES:
            raise ValueError(f"invalid asset category for {code}: {category!r}")
        normalized[code] = category
    return normalized


def aggregate_category_values(
    asset_values: Mapping[str, float], asset_categories: Mapping[str, str]
) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    for code, raw_value in asset_values.items():
        value = float(raw_value or 0.0)
        if value <= 0:
            continue
        category = asset_categories.get(code, DEFAULT_ASSET_CATEGORY)
        if category not in ASSET_CATEGORIES:
            raise ValueError(f"invalid asset category for {code}: {category!r}")
        totals[category] += value
    return dict(totals)


def calculate_exposure_metrics(
    asset_values: Mapping[str, float],
    *,
    total_wealth: float,
    asset_categories: Mapping[str, str],
) -> dict[str, object]:
    category_values = aggregate_category_values(asset_values, asset_categories)
    denom = max(0.0, float(total_wealth or 0.0))
    exposures = {
        cat: (val / denom if denom > 0 else 0.0) for cat, val in category_values.items()
    }
    return {
        "category_values": category_values,
        "category_exposures": exposures,
        "equity_exposure": exposures.get("equity", 0.0),
        "risk_asset_exposure": sum(
            exp for cat, exp in exposures.items() if cat in RISK_ASSET_CATEGORIES
        ),
    }


# --- Canonical hashing ---
def _canonicalize(value: Any) -> Any:
    if is_dataclass(value):
        return _canonicalize(asdict(value))
    if hasattr(value, "model_dump"):
        return _canonicalize(value.model_dump(mode="python"))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {
            str(k): _canonicalize(v)
            for k, v in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (set, frozenset)):
        return sorted((_canonicalize(item) for item in value), key=repr)
    if isinstance(value, (list, tuple)):
        return [_canonicalize(item) for item in value]
    if isinstance(value, pd.Series):
        return {
            "index": [_canonicalize(i) for i in value.index],
            "values": [_canonicalize(v) for v in value.tolist()],
            "name": value.name,
        }
    if isinstance(value, pd.DataFrame):
        return {
            "index": [_canonicalize(i) for i in value.index],
            "columns": [str(c) for c in value.columns],
            "values": [[_canonicalize(v) for v in row] for row in value.to_numpy()],
        }
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.generic):
        return _canonicalize(value.item())
    if isinstance(value, float):
        return finite_number(value, "canonical value")
    return value


def canonical_hash(value: Any) -> str:
    payload = json.dumps(
        _canonicalize(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# --- Immutable market & execution contracts ---
def _validated_series(values: pd.Series, name: str) -> pd.Series:
    if not isinstance(values, pd.Series):
        raise ValueError(f"{name} must be a pandas Series")
    parsed = values.astype(float).replace([np.inf, -np.inf], np.nan)
    if parsed.isna().any():
        raise ValueError(f"{name} must contain only finite observations")
    if (parsed <= 0).any():
        raise ValueError(f"{name} must be strictly positive")
    parsed.index = pd.to_datetime(parsed.index)
    if parsed.index.has_duplicates:
        raise ValueError(f"{name} index must not contain duplicates")
    return parsed.sort_index()


@dataclass(frozen=True)
class CorporateAction:
    asset_code: str
    kind: CorporateActionKind
    record_date: pd.Timestamp | None = None
    ex_date: pd.Timestamp | None = None
    payment_date: pd.Timestamp | None = None
    confirmation_date: pd.Timestamp | None = None
    cash_per_share: float = 0.0
    split_ratio: float = 1.0
    source: str = ""
    observed_at: pd.Timestamp | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"cash_distribution", "split"}:
            raise ValueError(f"unsupported corporate action kind: {self.kind}")
        object.__setattr__(
            self,
            "cash_per_share",
            non_negative_number(self.cash_per_share, "cash_per_share"),
        )
        ratio = finite_number(self.split_ratio, "split_ratio")
        if ratio <= 0:
            raise ValueError("split_ratio must be positive")
        object.__setattr__(self, "split_ratio", ratio)
        for attr in (
            "record_date",
            "ex_date",
            "payment_date",
            "confirmation_date",
            "observed_at",
        ):
            raw = getattr(self, attr)
            if raw is not None:
                object.__setattr__(self, attr, pd.Timestamp(raw))


@dataclass(frozen=True)
class AssetPriceSeries:
    asset_code: str
    values: pd.Series
    source: str
    observed_at: pd.Timestamp
    availability_quality: AvailabilityQuality = "observed"

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "values", _validated_series(self.values, "price series")
        )
        object.__setattr__(self, "observed_at", pd.Timestamp(self.observed_at))
        if self.availability_quality not in {"observed", "inferred"}:
            raise ValueError("invalid availability_quality")


@dataclass(frozen=True)
class AssetTotalReturnSeries:
    asset_code: str
    values: pd.Series
    source: str
    return_policy: str = "reinvested_total_return"

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "values", _validated_series(self.values, "total return series")
        )


@dataclass(frozen=True)
class ReturnQuality:
    status: ReturnQualityStatus
    corporate_action_coverage_complete: bool
    reconciliation_error: float | None = None
    reconciliation_tolerance: float | None = None
    availability_quality: AvailabilityQuality = "inferred"
    warnings: tuple[str, ...] = ()
    reconciliation_error_unit: str | None = None
    reconciliation_precision_basis: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in {"verified", "reconciled", "partial", "unsupported"}:
            raise ValueError("invalid return quality status")
        for attr in ("reconciliation_error", "reconciliation_tolerance"):
            val = getattr(self, attr)
            if val is not None:
                object.__setattr__(self, attr, non_negative_number(val, attr))
        if self.availability_quality not in {"observed", "inferred"}:
            raise ValueError("invalid availability_quality")


def asset_return_verified(
    return_quality: Mapping[str, ReturnQuality], code: str
) -> bool:
    item = return_quality.get(code)
    return (
        item is not None
        and item.status in {"verified", "reconciled"}
        and item.corporate_action_coverage_complete
    )


def required_return_quality(quality, exit_codes, holdings, weights):
    """An unquoted exited fund needs no evidence when the account has no exposure."""
    return {
        code: item
        for code, item in quality.items()
        if not (
            NO_OBSERVATIONS_AT_CUTOFF in item.warnings
            and code in exit_codes
            and holdings.get(code, 0.0) == 0
            and weights.get(code, 0.0) == 0
        )
    }


@dataclass(frozen=True)
class MarketSnapshot:
    price_series: Mapping[str, AssetPriceSeries]
    total_return_series: Mapping[str, AssetTotalReturnSeries]
    corporate_actions: tuple[CorporateAction, ...]
    return_quality: Mapping[str, ReturnQuality]
    fetched_at: pd.Timestamp
    available_at: Mapping[str, pd.Timestamp]
    source: str
    data_hash: str = field(default="")

    def __post_init__(self) -> None:
        object.__setattr__(self, "fetched_at", pd.Timestamp(self.fetched_at))
        avail = {str(c): pd.Timestamp(ts) for c, ts in self.available_at.items()}
        object.__setattr__(self, "available_at", avail)
        codes = set(self.price_series)
        if codes != set(self.total_return_series) or codes != set(self.return_quality):
            raise ValueError(
                "market snapshot series and quality must cover identical assets"
            )
        if codes != set(avail):
            raise ValueError("available_at must cover every market snapshot asset")
        for code in codes:
            q = self.return_quality[code]
            missing = NO_OBSERVATIONS_AT_CUTOFF in q.warnings
            if (
                self.price_series[code].values.empty != missing
                or self.total_return_series[code].values.empty != missing
                or (missing and q.status != "unsupported")
            ):
                raise ValueError("empty histories must record missing cutoff evidence")
        if not self.data_hash:
            object.__setattr__(
                self,
                "data_hash",
                canonical_hash(
                    {
                        "prices": self.price_series,
                        "total_returns": self.total_return_series,
                        "actions": self.corporate_actions,
                        "quality": self.return_quality,
                        "fetched_at": self.fetched_at,
                        "available_at": avail,
                        "source": self.source,
                    }
                ),
            )


@dataclass(frozen=True)
class ExecutionAmount:
    gross_cash_out: float
    net_asset_add: float
    buy_fee: float

    def __post_init__(self) -> None:
        gross = non_negative_number(self.gross_cash_out, "gross_cash_out")
        net = non_negative_number(self.net_asset_add, "net_asset_add")
        fee = non_negative_number(self.buy_fee, "buy_fee")
        if abs(gross - net - fee) > max(1e-8, gross * 1e-10):
            raise ValueError("gross_cash_out must equal net_asset_add plus buy_fee")
        object.__setattr__(self, "gross_cash_out", gross)
        object.__setattr__(self, "net_asset_add", net)
        object.__setattr__(self, "buy_fee", fee)


@dataclass(frozen=True)
class SubstitutionGroup:
    group_id: str
    primary_fund: str
    substitutes: tuple[str, ...]
    target_amount: float | None = None

    def __post_init__(self) -> None:
        if not self.group_id or not self.primary_fund:
            raise ValueError("substitution group id and primary fund are required")
        if not self.substitutes:
            raise ValueError("substitution group must contain a substitute")
        if self.primary_fund in self.substitutes:
            raise ValueError("primary fund cannot substitute for itself")
        if len(set(self.substitutes)) != len(self.substitutes):
            raise ValueError("substitution group contains duplicate substitutes")
        if self.target_amount is not None:
            object.__setattr__(
                self,
                "target_amount",
                non_negative_number(self.target_amount, "substitution target_amount"),
            )
