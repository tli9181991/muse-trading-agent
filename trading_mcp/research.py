from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.config import Settings
from app.database import Store
from app.providers.market import MarketDataProvider, MockMarketDataProvider
from app.risk.engine import portfolio
from app.services.clock import iso
from app.strategies.engine import MarketRegimeEngine, indicators, perf, sector_scores, setup_types, signals

Symbol = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Z][A-Z0-9.]{0,9}$")]
Interval = Literal["1d", "5m", "15m"]
Limit = Annotated[int, Field(ge=1, le=250)]
REPLAY_TIME = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)
SECTOR_NAMES = {"XLK": "Technology", "XLE": "Energy"}


class Research:
    def __init__(self, store: Store, provider: MarketDataProvider | None = None):
        self.store = store
        self.provider = provider or MockMarketDataProvider("breaking")
        self.settings = Settings()

    def result(self, **values):
        return {"simulated": True, "as_of": iso(REPLAY_TIME), **values}

    def bars(self, ticker, interval="1d", limit=205):
        return self.provider.bars(ticker, interval, REPLAY_TIME, limit)

    def snapshot(self, ticker):
        bars = self.bars(ticker, "5m", 2)
        return {"ticker": ticker, "price": bars[-1].close, "timestamp": iso(bars[-1].timestamp),
                "change_pct": 100 * perf([bar.close for bar in bars], 1)}

    def regime(self):
        return MarketRegimeEngine().evaluate(self.bars("QQQ"))

    def series(self):
        tickers = {"QQQ", *self.settings.watchlist, *self.settings.watchlist.values()}
        return {ticker: [bar.close for bar in self.bars(ticker)] for ticker in sorted(tickers)}

    def sectors(self, series):
        return sector_scores(series, set(self.settings.watchlist.values()))

    def scan(self, series, sectors, regime):
        candidates = []
        for ticker, sector in self.settings.watchlist.items():
            intraday = self.bars(ticker, "5m", 78)
            features = indicators(intraday, self.settings)
            closes, benchmark = series[ticker], series["QQQ"]
            relative = perf(closes, 20) - perf(benchmark, 20)
            prior = perf(closes[:-5], 20) - perf(benchmark[:-5], 20)
            candidates.append({
                "ticker": ticker, "sector": sector,
                "setups": sorted(setup_types(features, closes, relative, prior, self.settings)),
                "relative_strength_20d": relative,
                "relative_volume": features["relative_volume"],
                "volume_confirmed": features["relative_volume"] >= self.settings.relative_volume,
                "signals": signals(ticker, sector, intraday[-1], features, series, sectors,
                                   regime, self.settings, REPLAY_TIME),
            })
        return candidates

    def themes(self, sectors):
        return [{"theme": SECTOR_NAMES.get(sector, sector), "sector": sector, **metrics,
                 "tickers": [ticker for ticker, group in self.settings.watchlist.items() if group == sector]}
                for sector, metrics in sectors.items()]

    def records(self, table, limit=30, status=None):
        with self.store.transaction() as repo:
            return repo.list(table, limit, status)

    def portfolio(self):
        with self.store.transaction() as repo:
            return portfolio(repo, self.settings, REPLAY_TIME)
