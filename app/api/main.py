from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.agents.daily import DailyMarketResearchAgent
from app.agents.monitor import IntradayMonitoringAgent
from app.config import Settings, env
from app.database import Store
from app.execution.paper import approve, request_close
from app.providers.market import market_provider
from app.research.arena import compare, queue
from app.research.evaluation import trade_metrics
from app.research.replay import replay
from app.research.weekly import review
from app.research.usage import summarize
from app.research.router import export, research_once, save_result
from app.risk.engine import portfolio
from app.schemas import Decision, ProposalApproval, ResearchImport, RunRequest
from app.services.clock import NY, calendar, iso, utcnow
from app.services.demo import advance, effective_now


class RecordResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    at: str
    status: str


class ArenaRequest(BaseModel):
    providers: set[Literal["qwen", "gemini", "muse"]] = Field(min_length=1, max_length=3)


class Health(BaseModel):
    status: str
    mode: str
    market_data_provider: str


def create_app(store=None):
    store = store or Store()

    @asynccontextmanager
    async def lifespan(app):
        store.migrate()
        with store.transaction() as repo:
            repo.settings()
        yield

    api = FastAPI(title="Personal Trading Agent", version="0.1.0", lifespan=lifespan)
    monitor = IntradayMonitoringAgent(store)

    def require(row, message):
        if not row:
            raise HTTPException(404, message)
        return row

    def rows(table, limit=200, status=None):
        with store.transaction() as repo:
            return repo.list(table, limit, status)

    def setting_changes(**updates):
        with store.transaction(write=True) as repo:
            current = repo.settings()
            new = Settings.model_validate({**current.model_dump(), **updates})
            if repo.list("Fill", 1) and new.paper_initial_equity != current.paper_initial_equity:
                raise HTTPException(409, "Initial equity is fixed after the first fill")
            repo.put("ApplicationSetting", "settings", iso(utcnow()), {"value": new.model_dump(mode="json")})
            for ticker, sector in new.watchlist.items():
                repo.put("Watchlist", ticker, iso(utcnow()), {"ticker": ticker, "sector": sector})
            return new

    @api.get("/health")
    def health() -> Health:
        with store.transaction() as repo:
            repo.settings()
        return Health(status="ok", mode=env.app_mode, market_data_provider=env.market_data_provider)

    @api.get("/market/regime")
    def regime() -> dict[str, Any]:
        with store.transaction() as repo:
            return repo.get("MarketSession", "current") or {"regime": "UNKNOWN", "is_open": False}

    @api.get("/market/watchlist")
    def watchlist() -> dict[str, str]:
        with store.transaction() as repo:
            return repo.settings().watchlist

    @api.get("/market/quotes")
    def quotes() -> list[RecordResponse]:
        with store.transaction() as repo:
            now, settings = effective_now(repo), repo.settings()
            result = repo.list("MarketQuote")
            for item in result:
                if item.get("timestamp"):
                    age = (now - datetime.fromisoformat(item["timestamp"])).total_seconds()
                    item["latency_seconds"] = age
                    item["fresh"] = item["fresh"] and 0 <= age <= settings.max_data_age_seconds
            return result

    @api.get("/market/bars")
    def bars(ticker: str = "QQQ", interval: str = "1d", limit: int = Query(220, ge=1, le=1000)) -> list[RecordResponse]:
        matches = [r for r in rows("MarketBar", None, interval) if r["ticker"] == ticker]
        return list(reversed(matches[:limit]))

    @api.get("/themes")
    def themes() -> list[RecordResponse]:
        return sorted(rows("MarketTheme"), key=lambda theme: theme["relevance_score"], reverse=True)

    @api.get("/themes/{theme_id}")
    def theme(theme_id: str) -> dict[str, Any]:
        with store.transaction() as repo:
            item = require(repo.get("MarketTheme", theme_id), "Unknown theme")
            return {"theme": item, "events": [repo.get("MarketEvent", eid) for eid in item["supporting_event_ids"]],
                    "research": [r for r in repo.list("ResearchReport", 200)
                                 if any(t["theme_name"] == item["theme_name"] for t in r["themes"])],
                    "evaluations": [r for r in repo.list("AlphaEvaluation", 200) if r["theme_id"] == theme_id]}

    @api.get("/events")
    def events() -> list[RecordResponse]:
        return rows("MarketEvent")

    @api.get("/research/tasks")
    def tasks() -> list[RecordResponse]:
        return rows("ResearchTask")

    @api.get("/research/reports")
    def reports() -> list[RecordResponse]:
        return rows("ResearchReport")

    @api.post("/research/trigger")
    def daily() -> dict[str, Any]:
        with store.transaction() as repo:
            now = effective_now(repo)
        try:
            return DailyMarketResearchAgent().run(store, market_provider(), now) or {"status": "already_reported"}
        except Exception as exc:
            raise HTTPException(503, f"Daily research failed ({type(exc).__name__})") from exc

    @api.post("/research/import")
    def import_research(body: ResearchImport) -> RecordResponse:
        with store.transaction(write=True) as repo:
            task = None
            if body.task_id:
                task = require(repo.get("ResearchTask", body.task_id), "Unknown research task")
                if task["event_id"] != body.event_id:
                    raise HTTPException(422, "Event ID does not match the task")
                if task["status"] != "manual":
                    raise HTTPException(409, "Only manual research tasks accept imports")
            now = effective_now(repo)
            if body.market_session:
                import pandas as pd

                session = pd.Timestamp(body.market_session)
                if not calendar().is_session(session) or calendar().session_close(session) > now:
                    raise HTTPException(422, "Market session must be completed")
            return save_result(repo, body.result, body.provider, now, task=task,
                               session=str(body.market_session) if body.market_session else None)

    @api.get("/research/tasks/{task_id}/export")
    def export_task(task_id: str) -> dict[str, Any]:
        with store.transaction() as repo:
            return export(require(repo.get("ResearchTask", task_id), "Unknown research task"))

    @api.get("/signals")
    def signals() -> list[RecordResponse]:
        return rows("StrategySignal")

    @api.get("/portfolio")
    def balances() -> dict[str, Any]:
        with store.transaction() as repo:
            return {**portfolio(repo, repo.settings(), effective_now(repo)),
                    "snapshots": repo.list("PortfolioSnapshot"), "simulated": True}

    @api.get("/orders")
    def orders() -> list[RecordResponse]:
        return rows("Order")

    @api.get("/trades")
    def trades() -> list[RecordResponse]:
        return rows("Fill")

    @api.get("/trade-proposals")
    def proposals() -> list[RecordResponse]:
        return rows("TradeProposal")

    @api.post("/trade-proposals/{proposal_id}/approve")
    def approve_proposal(proposal_id: str, body: ProposalApproval = ProposalApproval()) -> RecordResponse:
        with store.transaction(write=True) as repo:
            proposal = require(repo.get("TradeProposal", proposal_id), "Unknown trade proposal")
            try:
                return approve(repo, proposal, repo.settings(), effective_now(repo), body.order_type, body.limit_price)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @api.post("/trade-proposals/{proposal_id}/reject")
    def reject_proposal(proposal_id: str) -> RecordResponse:
        with store.transaction(write=True) as repo:
            proposal = require(repo.get("TradeProposal", proposal_id), "Unknown trade proposal")
            if proposal["status"] != "pending":
                raise HTTPException(409, "Proposal is no longer pending")
            return repo.put("TradeProposal", proposal_id, proposal["at"], {**proposal, "reason": "user_rejected"}, "rejected")

    @api.post("/orders/{order_id}/cancel")
    def cancel_order(order_id: str) -> RecordResponse:
        with store.transaction(write=True) as repo:
            order = require(repo.get("Order", order_id), "Unknown order")
            if order["status"] != "pending":
                raise HTTPException(409, "Order is no longer pending")
            return repo.put("Order", order_id, order["at"], order, "canceled")

    @api.post("/positions/{ticker}/close")
    def close_position(ticker: str) -> RecordResponse:
        with store.transaction(write=True) as repo:
            try:
                return request_close(repo, ticker, effective_now(repo))
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @api.post("/monitoring/start")
    def start() -> Settings:
        return setting_changes(monitoring=True)

    @api.post("/monitoring/stop")
    def stop() -> Settings:
        return setting_changes(monitoring=False)

    @api.post("/monitoring/run-once")
    def run_once(body: RunRequest = RunRequest()) -> dict[str, Any]:
        if env.app_mode != "demo" and body.scenario != "normal":
            raise HTTPException(409, "Synthetic scenarios require demo mode")
        now = advance(store, body.scenario)
        return monitor.run(now, body.scenario, force=True)

    @api.post("/demo/research-step")
    def demo_research() -> dict[str, bool]:
        if env.app_mode != "demo":
            raise HTTPException(409, "Demo only")
        with store.transaction() as repo:
            now = effective_now(repo)
        return {"processed": research_once(store, now)}

    @api.get("/agents/status")
    def agents() -> dict[str, Any]:
        with store.transaction() as repo:
            settings = repo.settings()
            worker = repo.get("AgentRun", "worker")
            return {"monitoring": settings.monitoring, "worker": worker,
                    "run_history": repo.list("AgentRun", 20), "market_data": env.market_data_provider,
                    "news": env.news_provider, "muse": env.muse_mode, "qwen_enabled": settings.enable_qwen,
                    "gemini_enabled": settings.enable_gemini,
                    "providers": {"ibkr_mcp": "simulation only", "ib_gateway": "requires authenticated read-only Gateway",
                                  "qwen": "configured" if env.qwen_api_key and env.qwen_base_url else "unconfigured",
                                  "gemini": "configured" if env.gemini_api_key else "unconfigured"},
                    "notifications": repo.list("AuditLog", 20)}

    @api.get("/usage")
    def usage() -> dict[str, Any]:
        with store.transaction() as repo:
            runs = [r for r in repo.list("AgentRun", limit=None) if r["agent"] == "intraday"]
            records = repo.list("TokenUsage", limit=None)
            tasks = repo.list("ResearchTask", limit=None)
            metrics = summarize(records, tasks, effective_now(repo), repo.settings())
            return {**metrics, "monitoring_cycles": len(runs), "skipped_ai": sum(r.get("skipped_ai", 0) for r in runs),
                    "news_duplicates": sum(r.get("news_duplicates", 0) for r in runs),
                    "records": records,
                    "validated_reports": len(repo.list("ResearchReport", limit=None)),
                    "research_tasks": len(tasks)}

    @api.get("/evaluation")
    def evaluation() -> dict[str, Any]:
        with store.transaction() as repo:
            fills = repo.list("Fill", limit=None)
            categories = {}
            for dimension in ("strategy", "regime"):
                categories[dimension] = {value: trade_metrics([f for f in fills if f.get(dimension) == value])
                                         for value in sorted({f[dimension] for f in fills if dimension in f})}
            return {"forward_returns": repo.list("AlphaEvaluation"), "trades": trade_metrics(fills),
                    "breakdown": categories, "signal_frequency": len(repo.list("StrategySignal", limit=None))}

    @api.post("/research/tasks/{task_id}/arena")
    def start_arena(task_id: str, body: ArenaRequest) -> dict[str, Any]:
        with store.transaction(write=True) as repo:
            try:
                return queue(repo, require(repo.get("ResearchTask", task_id), "Unknown task"),
                             body.providers, effective_now(repo))
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @api.get("/research/arena/{arena_id}")
    def battle(arena_id: str) -> dict[str, Any]:
        with store.transaction() as repo:
            result = compare(repo, arena_id)
            return require(result if result["tasks"] else None, "Unknown comparison")

    @api.get("/evaluation/weekly")
    def weekly_review() -> dict[str, Any]:
        with store.transaction() as repo:
            return review(repo, effective_now(repo))

    @api.get("/evaluation/replay")
    def historical_replay() -> dict[str, Any]:
        with store.transaction() as repo:
            return replay(repo, repo.settings())

    @api.get("/settings")
    def read_settings() -> Settings:
        with store.transaction() as repo:
            return repo.settings()

    @api.put("/settings")
    def update_settings(body: Settings) -> Settings:
        return setting_changes(**body.model_dump())

    @api.post("/risk/kill-switch")
    def kill_switch(body: Decision) -> Settings:
        return setting_changes(kill_switch=body.enabled)

    return api


app = create_app()
