import argparse
import json
from datetime import timedelta

import pandas as pd

from app.agents.daily import DailyMarketResearchAgent
from app.agents.monitor import IntradayMonitoringAgent
from app.config import env
from app.database import Store
from app.providers.market import MockMarketDataProvider
from app.research.router import research_once
from app.schemas import RunRequest
from app.services.clock import calendar, iso, latest_completed, utcnow

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Replay deterministic simulated US equity data")
    parser.add_argument("scenario", nargs="?", default="momentum")
    parser.add_argument("--whole-session", action="store_true")
    parser.add_argument("--database", default="sqlite:///./data/demo_replay.db")
    parser.add_argument("--session", help="Replay date in YYYY-MM-DD format")
    args = parser.parse_args()
    if env.app_mode != "demo" or env.market_data_provider != "mock" or env.news_provider != "mock":
        parser.error("Replay requires APP_MODE=demo and mock market and news providers")
    scenario = RunRequest(scenario=args.scenario).scenario
    store = Store(args.database)
    store.migrate()
    session = pd.Timestamp(args.session or latest_completed(utcnow()))
    if not calendar().is_session(session):
        parser.error("--session must be an XNYS trading session")
    start = calendar().session_open(session).to_pydatetime()
    end = calendar().session_close(session).to_pydatetime()
    monitor = IntradayMonitoringAgent(store)
    DailyMarketResearchAgent().run(store, MockMarketDataProvider(), start)
    with store.transaction(write=True) as repo:
        repo.put("ApplicationSetting", "demo_clock", iso(start), {"value": iso(start)})
    slots = range(1, int((end - start).total_seconds() / 300) + 1) if args.whole_session else [6]
    for slot in slots:
        now = start + timedelta(minutes=5 * slot)
        result = monitor.run(now, scenario if slot == 6 else "normal", force=True)
        research_once(store, now)
        print(json.dumps(result))
        if result["status"] == "failed":
            raise SystemExit(1)
        with store.transaction(write=True) as repo:
            repo.put("ApplicationSetting", "demo_clock", iso(now), {"value": iso(now)})