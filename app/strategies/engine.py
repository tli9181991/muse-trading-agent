from statistics import mean

import pandas as pd

from app.providers.news import digest
from app.services.clock import iso
from app.strategies import momentum, sector_leader, sector_rotation, stage_change


def perf(values, sessions):
    return values[-1] / values[-1 - sessions] - 1


class MarketRegimeEngine:
    def evaluate(self, bars):
        if len(bars) < 200:
            return {"regime": "UNKNOWN", "sma50": None, "sma200": None}
        closes = [bar.close for bar in bars]
        price, sma50, sma200 = closes[-1], mean(closes[-50:]), mean(closes[-200:])
        if price > sma50 > sma200:
            regime = "RISK_ON"
        elif min(sma50, sma200) < price < max(sma50, sma200):
            regime = "TRANSITION"
        elif price < min(sma50, sma200):
            regime = "RISK_OFF"
        else:
            regime = "UNKNOWN"
        return {"regime": regime, "price": price, "sma50": sma50, "sma200": sma200,
                "sma50_slope": sma50 / mean(closes[-55:-5]) - 1 if len(closes) >= 55 else None,
                "sma200_slope": sma200 / mean(closes[-205:-5]) - 1 if len(closes) >= 205 else None}


def indicators(bars, settings):
    if len(bars) < 2:
        return {}
    frame = pd.DataFrame([bar.model_dump() for bar in bars])
    close = frame["close"]
    prior_close = close.shift()
    true_range = pd.concat([frame.high - frame.low, (frame.high - prior_close).abs(),
                            (frame.low - prior_close).abs()], axis=1).max(axis=1)
    volume_sum = frame.volume.sum()
    history = frame.iloc[-settings.breakout_bars-1:-1]
    average_volume = float(history.volume.mean())
    ema9 = float(close.ewm(span=9, adjust=False).mean().iloc[-1])
    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    return {"change_5m": float(close.iloc[-1] / close.iloc[-2] - 1),
            "relative_volume": float(frame.volume.iloc[-1]) / average_volume if average_volume else 0,
            "vwap": float((((frame.high + frame.low + close) / 3) * frame.volume).sum() / volume_sum)
            if volume_sum else None, "ema9": ema9, "ema20": ema20,
            "atr": float(true_range.tail(14).mean()),
            "breakout": bool(close.iloc[-1] > history.high.max()),
            "breakdown": bool(close.iloc[-1] < history.low.min())}


def setup_types(intraday, closes, relative, prior_relative, settings):
    short, long = mean(closes[-20:]), mean(closes[-50:])
    base = closes[-21:-1]
    narrow = max(base) / min(base) - 1 <= settings.consolidation_width
    if intraday["breakout"]:
        return {"Breakout", "Stage transition"} if narrow and short > long and relative > prior_relative else {"Breakout"}
    if narrow and short <= long:
        return {"Consolidation"}
    if short > long and intraday["ema9"] > intraday["ema20"]:
        return {"Pullback" if intraday["change_5m"] < 0 else "Trend continuation"}
    return set()


STRATEGIES = {"Momentum": momentum.qualifies, "Sector Leader": sector_leader.qualifies,
              "Sector Rotation": sector_rotation.qualifies, "Stage Change": stage_change.qualifies}

def sector_scores(series, sectors):
    bench = series.get("QQQ", [])
    if len(bench) < 26:
        return {}
    ranks, previous = {}, {}
    for ticker in sectors:
        closes = series.get(ticker, [])
        if len(closes) >= 26:
            ranks[ticker] = perf(closes, 20) - perf(bench, 20)
            previous[ticker] = perf(closes[:-5], 20) - perf(bench[:-5], 20)
    ordered = sorted(ranks, key=lambda ticker: (-ranks[ticker], ticker))
    prior = sorted(previous, key=lambda ticker: (-previous[ticker], ticker))
    return {ticker: {"rs20": ranks[ticker], "rank": pos + 1,
                     "rank_improvement": prior.index(ticker) - pos, "improving": ranks[ticker] > previous[ticker]}
            for pos, ticker in enumerate(ordered)}


def signals(ticker, sector, bar, intraday, series, scores, regime, settings, now):
    closes, bench, peer = (series.get(symbol, []) for symbol in (ticker, "QQQ", sector))
    if len(closes) < 127 or min(len(bench), len(peer)) < 26 or sector not in scores:
        return []
    if not intraday or intraday["relative_volume"] < settings.relative_volume:
        return []
    rs = perf(closes, 20) - perf(bench, 20)
    prior = perf(closes[:-5], 20) - perf(bench[:-5], 20)
    setups = setup_types(intraday, closes, rs, prior, settings)
    features = {"setups": setups, "momentum_6_1": closes[-22] / closes[-127] - 1,
                "rs20": rs, "sector_rs20": scores[sector]["rs20"],
                "stock_sector_rs20": perf(closes, 20) - perf(peer, 20),
                "sector_momentum": perf(peer, 20), "improving_sector": scores[sector]["improving"],
                "above_ma": closes[-1] > mean(closes[-50:]),
                "consolidating": max(closes[-21:-1]) / min(closes[-21:-1]) - 1 <= settings.consolidation_width,
                "rank_improvement": scores[sector]["rank_improvement"], **intraday}
    distance = settings.atr_multiple * intraday["atr"]
    if distance <= 0 or bar.close <= distance:
        return []
    return [{"signal_id": digest(f"{ticker}:{label}:{bar.timestamp.isoformat()}"),
             "ticker": ticker, "sector": sector, "strategy_name": label,
             "setup_type": next(s for s in ["Stage transition", "Breakout", "Trend continuation", "Pullback", "Consolidation"]
                                if s in setups) if label == "Stage Change" else (
                                    "Breakout" if "Breakout" in setups else "Trend continuation"),
             "signal_timestamp": iso(now), "market_regime": regime, "entry_zone": [bar.close, bar.close + distance * .2],
             "stop_loss": bar.close - distance, "profit_target": bar.close + settings.default_reward_risk_ratio * distance,
             "risk_per_share": distance, "reward_risk_ratio": settings.default_reward_risk_ratio,
             "quantitative_evidence": {**features, "setups": sorted(setups)}, "related_theme_ids": [],
             "related_event_ids": [], "validation_status": "pending"}
            for label, check in STRATEGIES.items() if check(features, settings)]
