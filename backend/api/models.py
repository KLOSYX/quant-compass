"""Pydantic request and response models for portfolio, proxy search, and holdings import APIs."""

from datetime import date
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import (
    AliasChoices,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from core.domain import (
    DEFAULT_APPLY_FUND_FEES_TO_HISTORY,
    DEFAULT_CVAR_CONFIDENCE,
    DEFAULT_CVAR_LIMIT,
    DEFAULT_ESTIMATION_WINDOW,
    DEFAULT_MAX_DRAWDOWN_LIMIT,
    DEFAULT_RISK_HORIZON_DAYS,
    DEFAULT_STRATEGY_MODE,
)


def _reject_bool_number(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("numeric field must not be a boolean")
    return value


StrictFloat = Annotated[float, BeforeValidator(_reject_bool_number)]
_Code32 = Annotated[str, Field(max_length=32)]
_Name120 = Annotated[str, Field(max_length=120)]
_Money = Annotated[float, Field(ge=0, le=1e12)]


class FiniteBaseModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class ImportStrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class FundInvestmentLimit(FiniteBaseModel):
    daily_limit: Optional[StrictFloat] = None
    monthly_limit: Optional[StrictFloat] = None
    daily_used: StrictFloat = Field(default=0.0, ge=0)
    monthly_used: StrictFloat = Field(default=0.0, ge=0)
    limit_basis: Literal["gross_cash_out", "net_asset_add"] = "gross_cash_out"


class FundNamesRequest(FiniteBaseModel):
    fund_codes: List[str]


class ActualFillRequest(FiniteBaseModel):
    decision_hash: str
    filled_at: date
    fills: Dict[str, StrictFloat]
    fees: Dict[str, StrictFloat] = {}


class HistoryProxySpec(FiniteBaseModel):
    model_config = ConfigDict(extra="forbid")
    proxy_code: str = Field(pattern=r"^\d{6}(?:\.(?:SH|SZ))?$")
    source: Literal["auto", "etf_nav", "offline_etf_price", "fund_nav"] = "auto"


class ProxySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=r"^[0-9]{6}$")
    start_date: date
    end_date: date
    effective_start: date

    @model_validator(mode="after")
    def valid_range(self):
        if not (
            date(1900, 1, 1)
            <= self.start_date
            <= self.effective_start
            <= self.end_date
            <= date(2200, 12, 31)
        ):
            raise ValueError("Expected start_date <= effective_start <= end_date")
        return self


class PortfolioSettings(FiniteBaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    fund_codes: List[str]
    history_proxies: Dict[str, HistoryProxySpec] = Field(default_factory=dict)
    asset_categories: Dict[str, str] = {}
    substitute_for: Dict[str, str] = {}
    planning_period_days: int = Field(default=30, ge=1)
    planned_purchase_days: Optional[int] = Field(default=21, ge=1)
    min_purchase_amount: StrictFloat = Field(default=0.0, ge=0)
    amount_step: StrictFloat = Field(default=0.01, gt=0)
    apply_fund_fees_to_history: bool = DEFAULT_APPLY_FUND_FEES_TO_HISTORY
    risk_free_rate: Optional[StrictFloat] = None
    benchmark_rate: Optional[StrictFloat] = None
    strategy_mode: Literal["fixed_weight"] = DEFAULT_STRATEGY_MODE
    estimation_window: int = DEFAULT_ESTIMATION_WINDOW
    minimum_cash_reserve: StrictFloat = Field(default=0.0, ge=0)
    rebalance_enabled: bool = True
    rebalance_trim_mode: Literal["to_band", "to_target"] = Field(
        default="to_band",
        validation_alias=AliasChoices(
            "rebalance_trim_mode", "group_rebalance_trim_mode"
        ),
    )
    rebalance_band: StrictFloat = Field(default=0.02, ge=0, le=1)
    available_existing_cash: StrictFloat = Field(default=0.0, ge=0)
    carry_cash: StrictFloat = Field(default=0.0, ge=0)
    carry_confirmed: bool = Field(default=False, strict=True)
    pending_investment_proceeds: StrictFloat = Field(default=0.0, ge=0)
    pending_reserve_proceeds: StrictFloat = Field(default=0.0, ge=0)
    pending_sale_proceeds: StrictFloat = Field(default=0.0, ge=0)
    pending_sell_amounts: Dict[str, StrictFloat] = {}
    redemption_limits: Dict[str, StrictFloat] = {}
    planned_purchase_dates: List[date] = []
    enable_cvar_constraint: bool = True
    cvar_confidence: StrictFloat = DEFAULT_CVAR_CONFIDENCE
    cvar_limit: StrictFloat = DEFAULT_CVAR_LIMIT
    enable_drawdown_constraint: bool = True
    max_drawdown_limit: StrictFloat = DEFAULT_MAX_DRAWDOWN_LIMIT
    risk_horizon_days: int = DEFAULT_RISK_HORIZON_DAYS
    buy_fee: Dict[str, StrictFloat] = {}
    sell_fee: Dict[str, StrictFloat] = {}
    fund_investment_limits: Dict[str, FundInvestmentLimit] = {}
    allow_partial_return_data_for_research: bool = False

    @model_validator(mode="after")
    def validate_planning_days(self):
        fields = self.model_fields_set
        if "pending_sale_proceeds" in fields and fields & {
            "pending_investment_proceeds",
            "pending_reserve_proceeds",
        }:
            raise ValueError("pending_sale_proceeds conflicts with split proceeds")
        if getattr(self, "reuse_settled_sale_proceeds", False):
            raise ValueError("reuse_settled_sale_proceeds must be false")
        days = len(self.planned_purchase_dates) or (
            self.planned_purchase_days if self.planned_purchase_days is not None else 21
        )
        if days > self.planning_period_days:
            raise ValueError("planned_purchase_days cannot exceed planning_period_days")
        return self


class AnalysisRequest(PortfolioSettings):
    target_weights: Optional[Dict[str, StrictFloat]] = None
    fund_fees: Dict[str, StrictFloat]
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    include_strategy_frontier: bool = False
    initial_lump_sum: Optional[StrictFloat] = 10000.0
    monthly_investment: Optional[StrictFloat] = 1000.0


class StrategyBacktestRequest(PortfolioSettings):
    authorize_settled_next_period: bool = False
    weights: Dict[str, StrictFloat]
    fund_fees: Dict[str, StrictFloat]
    start_date: date
    end_date: date
    monthly_investment: StrictFloat
    initial_holdings: Dict[str, StrictFloat] = {}
    initial_cash: StrictFloat = 0.0
    exit_fund_codes: List[str] = []
    reuse_settled_sale_proceeds: bool = False
    include_walk_forward: bool = False
    account_distribution_policy: Literal["cash", "reinvest"] = "cash"


class CurrentRecommendationRequest(PortfolioSettings):
    @model_validator(mode="before")
    @classmethod
    def discard_research_proxies(cls, values):
        return (
            {k: v for k, v in values.items() if k != "history_proxies"}
            if isinstance(values, dict) and "history_proxies" in values
            else values
        )

    fund_fees: Dict[str, StrictFloat] = {}
    weights: Dict[str, StrictFloat]
    current_holdings: Dict[str, StrictFloat] = {}
    current_cash: StrictFloat = 0.0
    monthly_budget: StrictFloat
    exit_fund_codes: List[str] = []
    reuse_settled_sale_proceeds: bool = False


class ParseHoldingsImportRequest(ImportStrictModel):
    input_mode: Literal["csv", "text"] = "csv"
    content: Annotated[str, Field(min_length=1, max_length=240000)]
    selected_month: _Code32 | None = None
    selected_roles: (
        Annotated[list[Annotated[str, Field(max_length=40)]], Field(max_length=32)]
        | None
    ) = None
    workbench_funds: Annotated[dict[_Code32, _Name120], Field(max_length=128)] = Field(
        default_factory=dict
    )
    current_holdings: Annotated[dict[_Code32, _Money], Field(max_length=128)] = Field(
        default_factory=dict
    )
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
