from datetime import datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import JSON, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.research.router import save_result
from app.schemas import ResearchResult
from app.services.clock import iso, utcnow

from .research import Symbol

RecordId = Annotated[str, Field(min_length=1, max_length=160)]
Price = Annotated[float, Field(gt=0)]
Strategy = Literal["Momentum", "Sector Leader", "Sector Rotation", "Stage Change"]


class TradingPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    plan_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
    ticker: Symbol
    strategy: Strategy
    setup: Literal["Breakout", "Consolidation", "Pullback", "Trend continuation", "Stage transition"]
    rationale: Annotated[str, Field(min_length=1, max_length=4000)]
    entry_zone: tuple[Price, Price]
    stop_loss: Price
    profit_target: Price
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    required_regime: Literal["RISK_ON", "TRANSITION"]
    mode: Literal["paper"]

    @model_validator(mode="after")
    def validate_geometry(self):
        low, high = self.entry_zone
        if not self.stop_loss < low <= high < self.profit_target:
            raise ValueError("Expected stop loss below entry zone and target above it")
        if self.expires_at <= self.observed_at:
            raise ValueError("Expiration must follow the observation")
        return self


class EngineReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    decision: Literal["paper_validated", "rejected"]
    reason: Annotated[str, Field(min_length=1, max_length=1000)]
    entry_conditions: bool
    market_regime: bool
    position_sizing: bool
    risk_limits: bool
    data_freshness: bool

    @model_validator(mode="after")
    def require_checks(self):
        if self.decision == "paper_validated" and not all((
            self.entry_conditions, self.market_regime, self.position_sizing, self.risk_limits, self.data_freshness,
        )):
            raise ValueError("Every independent check must pass for paper validation")
        return self


class IntakeBase(DeclarativeBase):
    pass


class PlanRecord(IntakeBase):
    __tablename__ = "mcp_plan_inbox"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[str]
    status: Mapped[str] = mapped_column(String, index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    review: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    def as_dict(self):
        return {**self.payload, "id": self.id, "status": self.status, "created_at": self.created_at,
                "review": self.review, "simulated": True}


class Inbox:
    def __init__(self, store):
        self.store = store
        with store.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            IntakeBase.metadata.create_all(connection)

    def list(self, limit=30, status=None):
        query = select(PlanRecord).order_by(PlanRecord.created_at.desc(), PlanRecord.id.desc()).limit(limit)
        if status is not None:
            query = query.where(PlanRecord.status == status)
        with self.store.transaction() as repo:
            return [row.as_dict() for row in repo.session.scalars(query)]

    def status(self, plan_id):
        with self.store.transaction() as repo:
            row = repo.session.get(PlanRecord, plan_id)
            return row.as_dict() if row else None

    def submit(self, plan: TradingPlan):
        data = plan.model_dump(mode="json")
        with self.store.transaction(write=True) as repo:
            row = repo.session.get(PlanRecord, plan.plan_id)
            if row:
                if data != row.payload:
                    raise ValueError("This plan ID already holds a different plan")
            else:
                row = PlanRecord(id=plan.plan_id, created_at=iso(utcnow()),
                                 status="pending_validation", payload=data, review=None)
                repo.session.add(row)
            return row.as_dict()

    def review(self, plan_id: str, review: EngineReview, now: datetime | None = None):
        now = now or utcnow()
        result = review.model_dump(mode="json")
        with self.store.transaction(write=True) as repo:
            row = repo.session.get(PlanRecord, plan_id)
            if row is None:
                raise ValueError("Unknown plan ID")
            if row.review:
                if any(row.review[key] != value for key, value in result.items()):
                    raise ValueError("A different review has already been recorded")
                return row.as_dict()
            if review.decision == "paper_validated":
                plan = TradingPlan.model_validate(row.payload)
                if not plan.observed_at <= now < plan.expires_at:
                    raise ValueError("The plan is outside its observation and expiry window")
            row.status = review.decision
            row.review = {**result, "reviewed_at": iso(now)}
            return row.as_dict()


def submit_research_result(store, task_id: str, event_id: str, result: ResearchResult):
    with store.transaction(write=True) as repo:
        task = repo.get("ResearchTask", task_id)
        if not task or task["event_id"] != event_id:
            raise ValueError("Unknown task or mismatched event ID")
        if task["status"] == "completed":
            report = repo.get("ResearchReport", task["report_id"])
            if report and all(report.get(key) == value for key, value in result.model_dump(mode="json").items()):
                return report
        if task["status"] != "manual":
            raise ValueError("Only pending manual tasks accept research")
        return save_result(repo, result, "chatgpt-interactive", utcnow(), task=task)
