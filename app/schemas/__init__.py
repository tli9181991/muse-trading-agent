from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, model_validator


class Bar(BaseModel):
    model_config = {"allow_inf_nan": False}
    timestamp: AwareDatetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_ohlc(self):
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError("Invalid OHLC range")
        return self


class Article(BaseModel):
    title: str = Field(min_length=1)
    summary: str = ""
    source: str
    source_url: HttpUrl | None = None
    published_at: AwareDatetime
    associated_tickers: list[str] = Field(default_factory=list)
    category: str = "general"
    simulated: bool = False


class Source(BaseModel):
    title: str
    url: HttpUrl
    published_at: date


class Theme(BaseModel):
    theme_name: str = Field(min_length=1, max_length=150)
    lifecycle_stage: Literal["emerging", "hot", "accelerating", "stable", "weakening", "fading", "invalidated"]
    relevance_score: float = Field(ge=0, le=100)
    momentum_score: float = Field(ge=0, le=100)
    catalyst_score: float = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=1)
    candidate_tickers: list[str]
    evidence: list[str]
    counterarguments: list[str]
    source_references: list[Source] = Field(default_factory=list)


class ResearchResult(BaseModel):
    model_config = {"extra": "forbid"}
    report: str = Field(min_length=1, max_length=50000)
    evidence: list[str]
    counterarguments: list[str]
    confidence: float = Field(ge=0, le=1)
    missing_data: list[str]
    sources: list[Source]
    hypotheses: list[str] = Field(default_factory=list)
    themes: list[Theme] = Field(default_factory=list)
    candidate_tickers: list[str] = Field(default_factory=list)
    classification: str | None = None
    numerical_observations: dict[str, float | None] = Field(default_factory=dict)


class ResearchImport(BaseModel):
    task_id: str | None = None
    event_id: str | None = None
    market_session: date | None = None
    provider: str = Field(default="external", min_length=1, max_length=80)
    result: ResearchResult

    @model_validator(mode="after")
    def target(self):
        if bool(self.task_id) == bool(self.market_session):
            raise ValueError("Supply one task_id or market_session")
        return self


class Decision(BaseModel):
    enabled: bool


class RunRequest(BaseModel):
    scenario: Literal["normal", "momentum", "rotation", "selloff", "volume", "stale",
                      "missing", "holiday", "transition", "breaking", "duplicate",
                      "classification", "budget", "connector", "stop", "target"] = "normal"


class ProposalApproval(BaseModel):
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
