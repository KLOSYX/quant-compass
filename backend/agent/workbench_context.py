"""Strict snapshots of the local UI state, context header, and bridge errors."""

from collections import Counter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Stage = Literal["assets", "frontier", "holdings_budget", "recommendation", "backtest"]
SignalCode = Literal[
    "plan_ready",
    "plan_stale",
    "cash_reserve_shortfall",
    "purchase_limit_applied",
    "unspent_cash_remaining",
    "pending_settlement",
    "target_not_reached",
    "risk_preference_exceeded",
    "duplicate_exposure_warning",
    "history_window_short",
    "target_unconfirmed",
    "target_incompatible",
]
Code = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^\S+$")]
ShortText = Annotated[str, Field(max_length=120)]
Weight = Annotated[float, Field(ge=0, le=1)]
Money = Annotated[float, Field(ge=0)]
DecisionHash = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class BridgeError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable=False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable

    def details(self) -> dict:
        return {"code": self.code, "message": str(self), "retryable": self.retryable}


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False
    )


class Asset(StrictModel):
    code: Code
    name: ShortText | None
    category: ShortText | None
    substitute_for: Code | None


class AssetSnapshot(StrictModel):
    assets: Annotated[list[Asset], Field(max_length=64)]

    @model_validator(mode="after")
    def validate_assets(self):
        codes = {a.code for a in self.assets}
        if len(codes) != len(self.assets) or codes & {"Cash", "PendingCash"}:
            raise ValueError("Asset codes must be distinct eligible assets")
        if any(
            a.substitute_for is not None
            and (a.substitute_for not in codes or a.substitute_for == a.code)
            for a in self.assets
        ):
            raise ValueError("Invalid substitute relationship")
        return self


class Plan(StrictModel):
    status: Literal["missing", "current", "stale"]
    decision_hash: DecisionHash | None
    meta: AssetSnapshot | None

    @model_validator(mode="after")
    def validate_identity(self):
        if self.status == "missing":
            if self.decision_hash is not None or self.meta is not None:
                raise ValueError("A missing plan cannot have an identity")
        elif self.decision_hash is None:
            raise ValueError("A generated plan must have an identity")
        return self


class FrontierPoint(StrictModel):
    weights: Annotated[dict[Code, Weight], Field(max_length=64)]
    expected_return: float | None = Field(alias="return")
    risk: float | None


class Analysis(StrictModel):
    status: ShortText
    as_of: ShortText | None
    candidate_count: Annotated[int, Field(ge=0)]
    selected_point: FrontierPoint | None


class Budget(StrictModel):
    monthly_budget: Money | None
    current_cash: Money | None
    available_existing_cash: Money | None
    minimum_cash_reserve: Money | None


class BacktestResult(StrictModel):
    final_value: float | None
    monthly_max_drawdown: float | None
    total_invested: float | None


class Backtest(StrictModel):
    status: Literal["current", "stale"]
    start_date: ShortText | None
    end_date: ShortText | None
    reference: BacktestResult | None
    actual: BacktestResult | None


class WorkbenchContext(AssetSnapshot):
    version: Literal[1]
    language: Literal["zh", "en"]
    stage: Stage
    confirmed_target_weights: Annotated[dict[Code, Weight], Field(max_length=64)] | None
    plan: Plan
    analysis: Analysis | None
    budget: Budget | None
    backtest: Backtest | None
    status_signals: Annotated[list[SignalCode], Field(max_length=12)] | None = None

    @field_validator("status_signals")
    @classmethod
    def unique_signals(cls, value):
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Duplicate status signals are not supported")
        return value

    @field_validator("version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("Version must be an integer")
        return value

    @model_validator(mode="after")
    def validate_target_universe(self):
        if self.confirmed_target_weights is not None and not set(
            self.confirmed_target_weights
        ) <= {a.code for a in self.assets}:
            raise ValueError(
                "Confirmed target includes an asset outside the current pool"
            )
        return self


def format_context_header(context: WorkbenchContext) -> str:
    """Summarize non-sensitive workbench state without leaking raw holdings or amounts."""
    cats = Counter(a.category or "other" for a in context.assets)
    cat_s = ", ".join(f"{cat}:{n}" for cat, n in sorted(cats.items()))
    pool = f"{len(context.assets)} assets" + (f" ({cat_s})" if cat_s else "")
    lines = [
        f"Workbench language: {context.language}; stage: {context.stage}; plan: {context.plan.status}.",
        f"Pool: {pool}; confirmed_target: {'yes' if context.confirmed_target_weights is not None else 'no'}; "
        f"frontier_candidates: {context.analysis.candidate_count if context.analysis else 0}; "
        f"backtest: {context.backtest.status if context.backtest else 'none'}.",
    ]
    if context.status_signals:
        lines.append(
            f"Active workbench signals: {', '.join(context.status_signals)}. Use local tools for exact numbers."
        )
    return "\n".join(lines)
