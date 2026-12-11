import logging
from datetime import datetime, timedelta
from uuid import uuid4

from app.config import env
from app.execution.paper import process_bar, propose
from app.providers.market import fresh, market_provider
from app.providers.news import digest, ingest, news_provider
from app.research.evaluation import evaluate
from app.research.router import route
from app.risk.engine import portfolio
from app.services.clock import NY, iso, latest_completed, utcnow
from app.services.notifications import DashboardNotificationProvider
from app.strategies.engine import MarketRegimeEngine, indicators, sector_scores, signals


class IntradayMonitoringAgent:
    def __init__(self, store, market_factory=market_provider, news_factory=news_provider):
        self.store = store
        self.market_factory = market_factory
        self.news_factory = news_factory

    def run(self, now, scenario="normal", force=False):
        run_id = uuid4().hex
        wall = utcnow()
        with self.store.transaction(write=True) as repo:
            settings = repo.settings()
            if not settings.monitoring and not force:
                return {"status": "paused"}
            lease = repo.get("ApplicationSetting", "monitor_lease")
            if lease and datetime.fromisoformat(lease["expires"]) > wall:
                return {"status": "busy"}
            repo.put("ApplicationSetting", "monitor_lease", iso(wall),
                     {"owner": run_id, "expires": iso(wall + timedelta(minutes=15))})
            watermark = repo.get("ApplicationSetting", f"news:{env.news_provider}")
            baseline = datetime.fromisoformat(watermark["value"]) if watermark else now
            since = min(baseline, now) - timedelta(minutes=settings.news_overlap_minutes)
            local_day = now.astimezone(NY).date().isoformat()
            day = latest_completed(now)
            stored_daily = repo.get("ApplicationSetting", "daily_cache")
            daily_cache = stored_daily.get("value") if stored_daily else None
            positions = repo.list("Position", limit=None, status="open")
            orders = repo.list("Order", limit=None, status="pending")
            watchlist = settings.watchlist | {p["ticker"]: p["sector"] for p in positions}
            watchlist |= {o["ticker"]: o["sector"] for o in orders if o["side"] == "buy"}
        provider = None
        try:
            provider = self.market_factory(scenario)
            tickers = sorted({"QQQ", *watchlist, *watchlist.values()})
            bounds = provider.session(now)
            open_now = bool(bounds and bounds[0] <= now < bounds[1] and scenario != "holiday")
            baseline_scenario = scenario not in {"selloff", "transition", "rotation", "missing"}
            refresh_daily = not baseline_scenario or not daily_cache or daily_cache["session"] != day or daily_cache["tickers"] != tickers
            daily = ({ticker: provider.bars(ticker, "1d", now, 205) for ticker in tickers}
                     if refresh_daily else {})
            intraday = ({ticker: provider.bars(ticker, "5m", now, 78)
                         for ticker in sorted(set(watchlist) | {"QQQ"})} if open_now or (bounds and now == bounds[1]) else {})
            news_error = None
            try:
                if scenario == "connector":
                    raise ConnectionError("Simulated news connector failure")
                articles = self.news_factory(scenario).collect(since, now) if open_now else []
            except Exception as exc:
                articles, news_error = [], type(exc).__name__
            with self.store.transaction(write=True) as repo:
                if repo.get("ApplicationSetting", "monitor_lease")["owner"] != run_id:
                    return {"status": "lease_expired"}
                if refresh_daily:
                    valid_daily = {ticker: values for ticker, values in daily.items()
                                   if values and values[-1].timestamp <= now
                                   and values[-1].timestamp.astimezone(NY).date().isoformat() == day
                                   and all(before.timestamp < after.timestamp for before, after in zip(values, values[1:]))}
                    series = {ticker: [bar.close for bar in values] for ticker, values in valid_daily.items()}
                    regime = MarketRegimeEngine().evaluate(valid_daily.get("QQQ", []))
                    ranks = sector_scores(series, set(watchlist.values()))
                    if baseline_scenario and len(valid_daily) == len(tickers) and len(valid_daily["QQQ"]) >= 200:
                        repo.put("ApplicationSetting", "daily_cache", iso(now), {"value": {
                            "session": day, "tickers": tickers, "series": series, "regime": regime, "ranks": ranks}})
                    for ticker, values in valid_daily.items():
                        for bar in values:
                            self.persist_bar(repo, ticker, "1d", bar)
                else:
                    series, regime, ranks = (daily_cache[key] for key in ("series", "regime", "ranks"))
                repo.put("MarketSession", "current", iso(now), {**regime, "is_open": open_now,
                         "market_session": local_day, "last_completed_session": day, "sectors": ranks,
                         "simulated": env.app_mode == "demo"})
                settings = repo.settings()
                changed, duplicates = ingest(repo, articles, now, settings)
                notifications = DashboardNotificationProvider(repo)
                for event in changed:
                    if event["score"] >= settings.deep_threshold:
                        notifications.send("event:" + event["id"], event["title"], "info", now)
                if open_now and not news_error and now >= baseline:
                    repo.put("ApplicationSetting", f"news:{env.news_provider}", iso(now), {"value": iso(now)})
                if news_error:
                    repo.put("AuditLog", f"news:{local_day}:{news_error}", iso(now),
                             {"severity": "warning", "message": f"News collection failed ({news_error})"})
                for ticker, bars in intraday.items():
                    if (bars and bars[-1].timestamp > now) or any(
                        left.timestamp >= right.timestamp for left, right in zip(bars, bars[1:])
                    ):
                        bars = []
                    valid = fresh(bars, now, settings.max_data_age_seconds)
                    ind = indicators(bars, settings) if valid else {}
                    last = bars[-1] if bars else None
                    quote = repo.get("MarketQuote", ticker)
                    if last and quote and quote.get("timestamp") and iso(last.timestamp) < quote["timestamp"]:
                        valid, ind = False, {}
                    repo.put("MarketQuote", ticker, iso(now), {"ticker": ticker, "fresh": valid,
                             "price": last.close if last else None, "timestamp": iso(last.timestamp) if last else None,
                             "volume": last.volume if last else None, "simulated": env.app_mode == "demo",
                             "latency_seconds": (now - last.timestamp).total_seconds() if last else None, **ind})
                    newly_recorded = [bar for bar in bars if self.persist_bar(repo, ticker, "5m", bar)]
                    if not valid:
                        repo.put("AuditLog", f"stale:{ticker}:{local_day}", iso(now),
                                 {"severity": "warning", "message": f"{ticker} market data is missing or stale"})
                        continue
                    if ticker not in watchlist or not newly_recorded or newly_recorded[-1] != last:
                        continue
                    for bar in newly_recorded:
                        process_bar(repo, ticker, bar, settings, now, allow_entries=bar == last)
                    if ind.get("breakout") or ind.get("breakdown") or ind.get("relative_volume", 0) >= settings.relative_volume:
                        category = "breakout" if ind["breakout"] else "breakdown" if ind["breakdown"] else "volume"
                        key = digest(f"{local_day}:{ticker}:{category}")
                        if not repo.get("MarketEvent", key):
                            event = repo.put("MarketEvent", key, iso(now), {"kind": "quantitative",
                                             "title": f"{ticker} {category}", "category": category, "score": 38,
                                             "tickers": [ticker], "article_ids": [], "material": False,
                                             "version": 1, "simulated": env.app_mode == "demo"})
                            changed.append(event)
                    for signal in signals(ticker, watchlist[ticker], last, ind, series, ranks,
                                          regime["regime"], settings, now):
                        themes = [t for t in repo.list("MarketTheme", 40) if ticker in t["candidate_tickers"]]
                        signal["related_theme_ids"] = [t["id"] for t in themes]
                        signal["related_event_ids"] = [e["id"] for e in changed if ticker in e["tickers"]]
                        propose(repo, signal, settings, now)
                count = len(repo.list("ResearchTask", limit=None))
                route(repo, changed, settings, now)
                recorded = len(repo.list("ResearchTask", limit=None)) - count
                if (bounds and now >= bounds[1] and not open_now) or not repo.get("PortfolioSnapshot", local_day):
                    state = portfolio(repo, settings, now)
                    if bounds and now >= bounds[1]:
                        repo.put("PortfolioSnapshot", local_day, iso(now), {"session": local_day,
                                 "equity": state["equity"], "cash": state["cash"], "daily_pnl": state["daily_pnl"]})
                if refresh_daily:
                    evaluate(repo, now)
                return repo.put("AgentRun", run_id, iso(now), {"agent": "intraday", "scenario": scenario,
                                "events": len(changed), "news_duplicates": duplicates, "research_tasks": recorded,
                                "skipped_ai": int(recorded == 0), "news_error": news_error}, "success")
        except Exception as exc:
            logging.getLogger("monitor").exception("Monitoring run %s failed", run_id)
            with self.store.transaction(write=True) as repo:
                return repo.put("AgentRun", run_id, iso(now), {"agent": "intraday", "scenario": scenario,
                                "error": type(exc).__name__}, "failed")
        finally:
            if provider is not None:
                try:
                    provider.close()
                except Exception:
                    logging.getLogger("monitor").exception("Market provider cleanup failed")
            with self.store.transaction(write=True) as repo:
                lease = repo.get("ApplicationSetting", "monitor_lease")
                if lease and lease["owner"] == run_id:
                    repo.put("ApplicationSetting", "monitor_lease", iso(wall),
                             {"owner": run_id, "expires": iso(wall)})

    @staticmethod
    def persist_bar(repo, ticker, interval, bar):
        key = f"{ticker}:{interval}:{iso(bar.timestamp)}"
        if repo.get("MarketBar", key):
            return False
        repo.put("MarketBar", key, iso(bar.timestamp), {"ticker": ticker, **bar.model_dump(mode="json")}, interval)
        return True
