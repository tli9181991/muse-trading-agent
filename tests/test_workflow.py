from datetime import datetime, timedelta, UTC

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.agents.monitor import IntradayMonitoringAgent
from app.api.main import create_app
from app.config import Settings
from app.database import Store
from app.execution.paper import protective
from app.providers.market import MockMarketDataProvider, fresh
from app.research.replay import replay
from app.providers.news import MockNewsProvider, ingest
from app.research.router import priority, research_once, route
from app.schemas import Bar, ResearchResult
from app.services.clock import is_open, iso, latest_completed, session_bounds
from app.strategies.engine import MarketRegimeEngine, indicators

NOW = datetime(2026, 12, 10, 15, tzinfo=UTC)


@pytest.fixture
def store(tmp_path):
    database = Store(f"sqlite:///{tmp_path / 'test.db'}")
    database.migrate()
    return database


def test_calendar_respects_holiday_early_close_and_dst():
    assert not is_open(datetime(2026, 7, 3, 15, tzinfo=UTC))
    assert session_bounds(datetime(2026, 11, 27, 16, tzinfo=UTC))[1].hour == 18
    assert session_bounds(datetime(2026, 6, 1, 15, tzinfo=UTC))[0].hour == 13
    assert latest_completed(NOW) == "2026-12-09"


def test_invalid_data_and_missing_research_fields():
    with pytest.raises(ValidationError):
        Bar(timestamp=NOW, open=10, high=9, low=8, close=10, volume=1)
    with pytest.raises(ValidationError):
        ResearchResult(report="Incomplete")
    assert not fresh(MockMarketDataProvider("stale").bars("NVDA", "5m", NOW, 1), NOW, 480)
    assert not fresh(MockMarketDataProvider().bars("NVDA", "5m", NOW, 1), NOW - timedelta(seconds=1), 480)


def test_indicators_and_regime():
    provider = MockMarketDataProvider("momentum")
    result = indicators(provider.bars("NVDA", "5m", NOW, 78), Settings())
    assert result["breakout"] and result["relative_volume"] > 1.5 and result["atr"] > 0
    assert MarketRegimeEngine().evaluate([])["regime"] == "UNKNOWN"
    assert MarketRegimeEngine().evaluate(provider.bars("QQQ", "1d", NOW, 205))["regime"] == "RISK_ON"


def test_dedup_routing_budget_and_restart(store):
    cfg = Settings(max_deep_research_tasks_per_day=1, emergency_reserve=0)
    articles = MockNewsProvider("duplicate").collect(NOW - timedelta(minutes=10), NOW)
    with store.transaction(write=True) as repo:
        events, duplicates = ingest(repo, articles, NOW, cfg)
        assert duplicates == 1 and events[0]["score"] >= cfg.deep_threshold
        route(repo, events, cfg, NOW)
        route(repo, events, cfg, NOW)
        extra = repo.put("MarketEvent", "new-event", iso(NOW), events[0])
        route(repo, [extra], cfg, NOW)
        assert len(repo.list("ResearchTask")) == 1
        assert repo.list("AuditLog")
    reopened = Store(str(store.engine.url))
    reopened.migrate()
    with reopened.transaction() as repo:
        assert repo.list("ResearchTask")[0]["status"] == "manual"


def test_cluster_keeps_new_evidence(store):
    cfg = Settings()
    article = MockNewsProvider("breaking").collect(NOW, NOW)[0]
    with store.transaction(write=True) as repo:
        first, _ = ingest(repo, [article], NOW, cfg)
        new = article.model_copy(update={"summary": "New simulated estimate"})
        followup, dupes = ingest(repo, [new], NOW + timedelta(minutes=1), cfg)
        assert dupes == 0 and followup[0]["id"] == first[0]["id"]
        assert followup[0]["version"] == 2
        assert priority(cfg, 0, 0, 0, 0, 0) == 0


def set_clock(store, now):
    with store.transaction(write=True) as repo:
        repo.put("ApplicationSetting", "demo_clock", iso(now), {"value": iso(now)})


def test_monitor_manual_muse_and_paper_workflow(store):
    monitor = IntradayMonitoringAgent(store)
    first = monitor.run(NOW, "breaking")
    assert first["status"] == "success", first
    assert first["research_tasks"] == 1
    repeat = monitor.run(NOW, "duplicate")
    assert repeat["status"] == "success"
    assert repeat["research_tasks"] == 0
    set_clock(store, NOW)
    with TestClient(create_app(store)) as client:
        task = client.get("/research/tasks").json()[0]
        exported = client.get(f"/research/tasks/{task['id']}/export").json()
        assert exported["event_id"] == task["event_id"]
        payload = {"task_id": task["id"], "event_id": task["event_id"], "provider": "muse",
                   "result": {"report": "Simulated external research", "evidence": [],
                              "counterarguments": [], "missing_data": [], "confidence": .2, "sources": [],
                              "themes": [{"theme_name": "Simulated accelerator demand", "lifecycle_stage": "emerging",
                                          "relevance_score": 60, "momentum_score": 55, "catalyst_score": 50,
                                          "confidence": .2, "candidate_tickers": ["NVDA"], "evidence": [],
                                          "counterarguments": []}]}}
        assert client.post("/research/import", json=payload).status_code == 200
        theme = client.get("/themes").json()[0]
        assert theme["supporting_event_ids"] == [task["event_id"]]
        proposals = client.get("/trade-proposals").json()
        proposal = next((p for p in proposals if p["status"] == "pending"), None)
        assert proposal, proposals
        response = client.post(f"/trade-proposals/{proposal['id']}/approve")
        assert response.status_code == 200 and response.json()["status"] == "approved", response.text
        assert not client.get("/trades").json()
        assert monitor.run(NOW + timedelta(minutes=5), "momentum")["status"] == "success"
        trades = client.get("/trades").json()
        assert any(fill["side"] == "buy" for fill in trades), trades
        assert client.post("/risk/kill-switch", json={"enabled": True}).status_code == 200
        assert monitor.run(NOW + timedelta(minutes=20), "stop")["status"] == "success"
        assert any(f.get("reason") == "stop" for f in client.get("/trades").json())


def test_overlap_and_provider_failure(store):
    with store.transaction(write=True) as repo:
        repo.put("ApplicationSetting", "monitor_lease", iso(NOW), {"expires": "2040-01-01T00:00:00+00:00"})
    monitor = IntradayMonitoringAgent(store)
    assert monitor.run(NOW)["status"] == "busy"
    with store.transaction(write=True) as repo:
        repo.put("ApplicationSetting", "monitor_lease", iso(NOW), {"expires": iso(NOW)})

    def unavailable(scenario):
        raise TimeoutError("Mock connection timeout")

    result = IntradayMonitoringAgent(store, market_factory=unavailable).run(NOW)
    assert result["status"] == "failed" and result["error"] == "TimeoutError"
    assert monitor.run(NOW)["status"] == "success"


def test_no_events_no_research_and_lightweight_queue(store):
    monitor = IntradayMonitoringAgent(store)
    assert monitor.run(NOW, "normal")["skipped_ai"] == 1
    assert not research_once(store, NOW)
    result = monitor.run(NOW + timedelta(minutes=5), "classification")
    assert result["research_tasks"] == 1
    assert research_once(store, NOW + timedelta(minutes=5))
    with store.transaction() as repo:
        assert repo.list("TokenUsage")[0]["provider"] == "mock-qwen"
        assert repo.list("TokenUsage")[0]["total_tokens"] is None


def test_transition_and_stale_block_entries(store):
    monitor = IntradayMonitoringAgent(store)
    assert monitor.run(NOW, "transition")["status"] == "success"
    with store.transaction() as repo:
        signals = repo.list("StrategySignal")
        assert signals and all(s["reason"] == "market_regime" for s in signals)
    assert monitor.run(NOW + timedelta(minutes=25), "stale")["status"] == "success"
    with store.transaction() as repo:
        assert not repo.get("MarketQuote", "NVDA")["fresh"]


@pytest.mark.parametrize(("stop_first", "expected"), [(True, "stop"), (False, "target")])
def test_conservative_intrabar_policy(store, stop_first, expected):
    position = {"ticker": "NVDA", "entry": 100, "entry_fee": 0, "quantity": 2,
                "stop_loss": 98, "profit_target": 104, "initial_risk": 4, "entry_order_id": "seed",
                "strategy": "Momentum", "regime": "RISK_ON"}
    bar = Bar(timestamp=NOW, open=100, high=105, low=97, close=101, volume=1000)
    with store.transaction(write=True) as repo:
        protective(repo, position, bar, Settings(stop_first=stop_first))
        assert repo.list("Fill")[0]["reason"] == expected


def test_historical_replay_ignores_pre_signal_candles(store):
    signal = {"ticker": "NVDA", "strategy_name": "Momentum", "entry_zone": [100, 101],
              "signal_timestamp": iso(NOW), "stop_loss": 95, "profit_target": 110}
    with store.transaction(write=True) as repo:
        repo.put("StrategySignal", "history", iso(NOW), signal)
        for minutes, high, low in [(0, 120, 98), (5, 101, 97), (10, 102, 94)]:
            stamp = NOW + timedelta(minutes=minutes)
            repo.put("MarketBar", str(minutes), iso(stamp), {"ticker": "NVDA", "open": 100,
                     "high": high, "low": low, "close": 100}, "5m")
        assert replay(repo, Settings())["results"][0]["outcome"] == "stop"
