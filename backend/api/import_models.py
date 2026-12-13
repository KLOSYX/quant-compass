"""Pydantic request/response models for smart holdings import."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class ImportStrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ParseHoldingsImportRequest(ImportStrictModel):
    input_mode: Literal["csv", "text"] = "csv"
    content: Annotated[str, Field(min_length=1, max_length=240000)]
    selected_month: Annotated[str, Field(max_length=32)] | None = None
    selected_roles: (
        Annotated[list[Annotated[str, Field(max_length=40)]], Field(max_length=32)]
        | None
    ) = None
    workbench_funds: Annotated[
        dict[
            Annotated[str, Field(max_length=32)], Annotated[str, Field(max_length=120)]
        ],
        Field(max_length=128),
    ] = Field(default_factory=dict)
    current_holdings: Annotated[
        dict[
            Annotated[str, Field(max_length=32)], Annotated[float, Field(ge=0, le=1e12)]
        ],
        Field(max_length=128),
    ] = Field(default_factory=dict)
    current_cash: float = Field(default=0.0, ge=0, le=1e12)
    target_has_risk_free: bool = False
    use_ai: bool = False
    provider: Literal["gemini", "openai"] = "gemini"
    cloud_consent: bool = False


class FundCandidate(ImportStrictModel):
    code: str
    name: str
    score: float
    in_workbench: bool
    asset_category: str


class ImportSourceRow(ImportStrictModel):
    row_id: str
    raw_name: str
    category: str
    channel: str
    role: str
    amount: float
    updated_at: str


class AiSuggestion(ImportStrictModel):
    suggested_code: str | None = None
    suggested_bucket: Literal["fund", "risk_free", "cash", "exclude"]
    suggested_category: str
    confidence: Literal["high", "medium", "low"]
    reason: str


class GroupedImportItem(ImportStrictModel):
    group_id: str
    bucket: Literal["fund", "risk_free", "cash", "exclude"]
    status: Literal["matched", "needs_review", "excluded"]
    raw_name: str
    category_label: str
    matched_code: str | None
    matched_name: str | None
    in_workbench: bool
    asset_category: str
    total_amount: float
    previous_amount: float | None
    delta: float | None
    reason: str
    warning: str | None
    candidates: list[FundCandidate]
    ai_suggestion: AiSuggestion | None = None
    source_rows: list[ImportSourceRow]


class UnmatchedExistingHolding(ImportStrictModel):
    code: str
    name: str
    current_amount: float


class ImportSummary(ImportStrictModel):
    row_count: int
    fund_group_count: int
    fund_total: float
    risk_free_total: float
    cash_total: float
    excluded_count: int
    excluded_total: float
    needs_review_count: int


class ParseHoldingsImportResponse(ImportStrictModel):
    input_mode: Literal["csv", "text"]
    available_months: list[str]
    selected_month: str | None
    available_roles: list[str]
    available_channels: list[str]
    parse_warnings: list[str]
    grouped_items: list[GroupedImportItem]
    summary: ImportSummary
    unmatched_existing_holdings: list[UnmatchedExistingHolding]
    ai_status: Literal[
        "not_requested", "not_needed", "applied", "unconfigured", "failed_fallback"
    ]
    catalog_available: bool


class FundSearchResult(ImportStrictModel):
    code: str
    name: str
    in_workbench: bool
    asset_category: str


class FundSearchResponse(ImportStrictModel):
    query: str
    items: list[FundSearchResult]
    catalog_available: bool
