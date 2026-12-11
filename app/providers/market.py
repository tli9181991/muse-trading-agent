from abc import ABC, abstractmethod
import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import sin
from threading import Lock
from time import monotonic, sleep

import pandas as pd

from app.config import env
from app.schemas import Bar
from app.services.clock import calendar, latest_completed, session_bounds


class MarketDataProvider(ABC):
    @abstractmethod
    def bars(self, ticker, interval, now, limit):
        """Return completed bars in chronological order."""

    def close(self):
        pass

    def session(self, now):
        return session_bounds(now)

    def quote(self, ticker, now):
        bars = self.bars(ticker, "5m", now, 1)
        if not bars:
            return None
        bar = bars[-1]
        return {"price": bar.close, "volume": bar.volume, "timestamp": bar.timestamp.isoformat(),
                "latency_seconds": (now - bar.timestamp).total_seconds(),
                "simulated": isinstance(self, MockMarketDataProvider), "basis": "completed bar"}


class MockMarketDataProvider(MarketDataProvider):
    def __init__(self, scenario="normal"):
        self.scenario = scenario

    def bars(self, ticker, interval, now, limit):
        if self.scenario == "missing" and ticker != "QQQ":
            return []
        if interval == "1d":
            when = pd.Timestamp(latest_completed(now))
            sessions = calendar().sessions
            idx = sessions.get_loc(when)
            stamps = [calendar().session_close(s).to_pydatetime()
                      for s in sessions[max(0, idx + 1 - limit):idx + 1]]
        else:
            bounds = session_bounds(now)
            if not bounds or self.scenario == "holiday":
                return []
            start, close = bounds
            delta = timedelta(minutes=int(interval[:-1]))
            end = min(close, now)
            if self.scenario == "stale":
                end -= timedelta(minutes=30)
            if end < start:
                return []
            count = (end - start) // delta
            stamps = [start + delta * i for i in range(max(1, count + 1 - limit), count + 1)]

        seed = int(sha256(ticker.encode()).hexdigest()[:5], 16)
        base = 45 + seed % 80
        candles = []
        for index, timestamp in enumerate(stamps):
            if interval == "1d":
                rank = calendar().sessions.get_loc(pd.Timestamp(timestamp.date()))
                close = base * (1 + (rank - 9000) * (.00049 + (35 if ticker == "NVDA" else seed % 20) / 100000))
                close *= 1 + .006 * sin(rank * .26 + seed)
                if ticker == "QQQ":
                    if self.scenario == "selloff":
                        close *= 1 - min(0.20, max(0, index - (len(stamps) - 20)) * .012)
                    if self.scenario == "transition" and index == len(stamps) - 1:
                        close *= .94
                if ticker == "XLK" and self.scenario == "rotation":
                    close *= 1 + max(0, index - (len(stamps) - 12)) * .007
            else:
                slot = int((timestamp - bounds[0]).total_seconds() / 300)
                close = base * (1 + .001 * sin(slot + seed))
                if ticker == "NVDA" and self.scenario in {"momentum", "breaking", "volume", "rotation", "transition", "stop", "target"}:
                    if 6 <= slot <= 9:
                        close *= 1.035
                    elif slot > 9:
                        close *= {"stop": .97, "target": 1.09}.get(self.scenario, 1.036)
            previous = candles[-1].close if candles else close
            volume = 10000 + seed % 1000
            if interval != "1d" and ticker == "NVDA" and self.scenario != "normal" and 6 <= slot <= 9:
                volume *= 5
            candles.append(Bar(timestamp=timestamp, open=previous, high=max(previous, close) * 1.001,
                               low=min(previous, close) * .999, close=close, volume=volume))
        return candles


class IBKRMCPMarketDataProvider(MockMarketDataProvider):
    def __init__(self, scenario="normal"):
        if env.app_mode != "demo":
            raise RuntimeError("IBKR MCP historical bar capability has not been verified")
        super().__init__(scenario)


class IBGatewayMarketDataProvider(MarketDataProvider):
    def __init__(self):
        from ib_async import IB

        if not env.ib_paper_account:
            raise ValueError("IB_PAPER_ACCOUNT is required for Gateway access")
        try:
            self.loop = asyncio.get_event_loop()
            self.owns_loop = False
        except RuntimeError:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.owns_loop = True
        self.ib = IB()
        self.lock = Lock()
        self.last_request = -10.0
        self.cache = {}

    def close(self):
        self.ib.disconnect()
        if self.owns_loop:
            self.loop.close()
            asyncio.set_event_loop(None)

    def health(self):
        return self.ib.isConnected()

    def bars(self, ticker, interval, now, limit):
        from ib_async import Stock

        key = (ticker, interval, limit, int(now.timestamp()) // 300)
        with self.lock:
            if key in self.cache:
                return self.cache[key]
            if not self.health():
                self.ib.connect(env.ib_host, env.ib_port, clientId=env.ib_client_id,
                                timeout=8, readonly=True, account=env.ib_paper_account)
                if env.ib_paper_account not in self.ib.managedAccounts():
                    self.ib.disconnect()
                    raise RuntimeError("Configured account was not returned by Gateway")
                self.ib.reqMarketDataType(env.ib_market_data_type)
            sleep(max(0, 1.1 - (monotonic() - self.last_request)))
            self.last_request = monotonic()
            try:
                bars = self.ib.reqHistoricalData(
                    Stock(ticker, "SMART", "USD"), endDateTime=now,
                    durationStr="2 Y" if interval == "1d" else "1 D",
                    barSizeSetting={"1d": "1 day", "5m": "5 mins", "15m": "15 mins"}[interval],
                    whatToShow="TRADES", useRTH=True, formatDate=2, timeout=12)
            except Exception:
                self.ib.disconnect()
                raise
            result = []
            for bar in bars:
                if interval == "1d":
                    stamp = calendar().session_close(pd.Timestamp(bar.date)).to_pydatetime()
                else:
                    stamp = bar.date.astimezone(UTC) + timedelta(minutes=int(interval[:-1]))
                if stamp <= now:
                    result.append(Bar(timestamp=stamp, open=bar.open, high=bar.high, low=bar.low,
                                      close=bar.close, volume=int(bar.volume)))
            if len(self.cache) > 500:
                self.cache.clear()
            self.cache[key] = result[-limit:]
            return self.cache[key]


def market_provider(scenario="normal"):
    if env.market_data_provider == "ib_gateway":
        return IBGatewayMarketDataProvider()
    if env.app_mode != "demo":
        raise RuntimeError("Simulated market data requires APP_MODE=demo")
    if env.market_data_provider == "ibkr_mcp":
        return IBKRMCPMarketDataProvider(scenario)
    return MockMarketDataProvider(scenario)


def fresh(bars, now, seconds):
    return bool(bars and 0 <= (now - bars[-1].timestamp).total_seconds() <= seconds)
