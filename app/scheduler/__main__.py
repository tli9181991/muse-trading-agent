import asyncio
import json
import logging
from datetime import datetime, timedelta

from app.agents.daily import DailyMarketResearchAgent
from app.agents.monitor import IntradayMonitoringAgent
from app.config import env
from app.database import Store
from app.providers.market import market_provider
from app.research.router import research_once
from app.services.clock import HK, is_open, iso, session_bounds, utcnow
from app.services.notifications import dispatch

logger = logging.getLogger("scheduler")


async def monitoring_loop(store):
    monitor = IntradayMonitoringAgent(store)
    daily = DailyMarketResearchAgent()
    while True:
        try:
            now = utcnow()
            with store.transaction() as repo:
                settings = repo.settings()
                replay = repo.get("ApplicationSetting", "demo_clock")
                runs = [r for r in repo.list("AgentRun", 30) if r["agent"] == "intraday"]
            if not replay or env.app_mode != "demo":
                bounds = session_bounds(now)
                due = not runs or now - datetime.fromisoformat(runs[0]["at"]) >= timedelta(seconds=settings.monitor_interval_seconds)
                closing = bool(bounds and bounds[1] <= now < bounds[1] + timedelta(minutes=10))
                if due and settings.monitoring and (is_open(now) or closing or not runs):
                    result = await asyncio.to_thread(monitor.run, now)
                    logger.info(json.dumps({"event": "monitoring", "status": result["status"], "at": iso(now)}))
                local = now.astimezone(HK)
                if local.weekday() in range(1, 6) and local.hour == 7 and local.minute in {30, 31, 32, 33, 34}:
                    await asyncio.to_thread(lambda: daily.run(store, market_provider(), now))
            with store.transaction(write=True) as repo:
                repo.put("AgentRun", "worker", iso(now), {"agent": "scheduler"}, "healthy")
        except Exception:
            logger.exception("Scheduler cycle failed")
        await asyncio.sleep(15)


async def research_loop(store):
    while True:
        try:
            with store.transaction() as repo:
                from app.services.demo import effective_now

                now = effective_now(repo)
            await asyncio.to_thread(research_once, store, now)
        except Exception:
            logger.exception("Research cycle failed")
        await asyncio.sleep(2)


async def notification_loop(store):
    while True:
        try:
            await asyncio.to_thread(dispatch, store, utcnow())
        except Exception:
            logger.exception("Notification cycle failed")
        await asyncio.sleep(30)


async def main():
    store = Store()
    store.migrate()
    await asyncio.gather(monitoring_loop(store), research_loop(store), notification_loop(store))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
