from datetime import datetime

import pandas as pd

from app.config import env
from app.research.router import save_result
from app.schemas import ResearchResult, Source, Theme
from app.services.clock import NY, calendar, latest_completed
from app.services.notifications import DashboardNotificationProvider
from app.strategies.engine import MarketRegimeEngine, sector_scores


class DailyMarketResearchAgent:
    def run(self, store, provider, now):
        try:
            return self._report(store, provider, now)
        finally:
            provider.close()

    def _report(self, store, provider, now):
        session = latest_completed(now)
        with store.transaction() as repo:
            settings = repo.settings()
            if any(r["market_session"] == session for r in repo.list("ResearchReport", limit=None)):
                return None
        close = calendar().session_close(pd.Timestamp(session)).to_pydatetime()
        sectors = set(settings.watchlist.values())
        bars = {symbol: provider.bars(symbol, "1d", close, 205)
                for symbol in sorted({"QQQ", *sectors, *settings.watchlist})}
        series = {symbol: [bar.close for bar in items] for symbol, items in bars.items()}
        rankings = sector_scores(series, sectors)
        regime = MarketRegimeEngine().evaluate(bars["QQQ"])
        themes = []
        for sector, rank in rankings.items():
            if rank["rs20"] <= 0:
                continue
            candidates = [ticker for ticker, mapped in settings.watchlist.items() if mapped == sector]
            signal = f"{sector} outperformed QQQ by {rank['rs20']:.2%} over 20 completed sessions."
            themes.append(Theme(theme_name=f"{sector} relative strength", lifecycle_stage="emerging",
                                relevance_score=60, momentum_score=min(100, rank["rs20"] * 1000),
                                catalyst_score=0, confidence=.4, candidate_tickers=candidates,
                                evidence=[signal], counterarguments=["Sector relative strength can reverse."]))
        with store.transaction(write=True) as repo:
            reports = repo.list("ResearchReport", limit=None)
            if any(report["market_session"] == session for report in reports):
                return None
            events = [event for event in repo.list("MarketEvent", 100)
                      if datetime.fromisoformat(event["at"]).astimezone(NY).date().isoformat() == session
                      and datetime.fromisoformat(event["at"]) <= close]
            evidence = [f"QQQ regime was {regime['regime']}."] + [
                f"{sector} relative return: {data['rs20']:.2%}" for sector, data in rankings.items()]
            evidence += [event["title"] for event in events[:8]]
            sources = {}
            for event in events[:8]:
                for article_id in event["article_ids"]:
                    article = repo.get("NewsArticle", article_id)
                    if article and article.get("source_url") and not article["simulated"]:
                        url = article["source_url"]
                        sources[url] = Source(title=article["title"], url=url,
                                              published_at=datetime.fromisoformat(article["published_at"]).date())
            lines = ["# " + ("Simulated " if env.app_mode == "demo" else "") + f"US market review · {session}",
                     "## Regime, sector rankings, and known events", *[f"- {item}" for item in evidence],
                     "## Candidate themes", *[f"- {t.theme_name}: {', '.join(t.candidate_tickers)}" for t in themes],
                     "## Validation", "Quantitative entry plans require fresh intraday data and independent risk validation."]
            result = ResearchResult(report="\n\n".join(lines), evidence=evidence,
                                    counterarguments=["Relative strength does not establish a persistent edge."],
                                    confidence=.45 if rankings else .1,
                                    missing_data=["Independently verified earnings, macro and policy coverage"],
                                    sources=list(sources.values()), themes=themes, hypotheses=["Relative leaders may continue outperforming."],
                                    candidate_tickers=sorted({ticker for t in themes for ticker in t.candidate_tickers}),
                                    numerical_observations={"qqq_close": regime.get("price")})
            report = save_result(repo, result, "deterministic", now, session=session)
            DashboardNotificationProvider(repo).send(f"daily:{session}",
                f"Daily market review ready for {session} · {len(themes)} themes · {regime['regime']}", "info", now)
            return report
