from collections import defaultdict
from datetime import datetime, timedelta

from app.research.evaluation import trade_metrics


def replay(repo, settings, count=100):
    """Evaluate stored entry plans against later recorded bars, one independent plan at a time."""
    signals = repo.list("StrategySignal", count)
    bars = defaultdict(list)
    for bar in reversed(repo.list("MarketBar", limit=None, status="5m")):
        bars[bar["ticker"]].append(bar)
    trades, details = [], []
    for signal in signals:
        origin = datetime.fromisoformat(signal["signal_timestamp"])
        eligible = [bar for bar in bars[signal["ticker"]]
                    if datetime.fromisoformat(bar["at"]) - timedelta(minutes=5) >= origin
                    and datetime.fromisoformat(bar["at"]) - origin <= timedelta(hours=8)]
        if not eligible:
            continue
        entry = eligible[0]["open"] * (1 + settings.slippage_bps / 10000)
        if not signal["stop_loss"] < entry <= signal["entry_zone"][1]:
            continue
        for bar in eligible:
            low_hit = bar["low"] <= signal["stop_loss"]
            target_hit = bar["high"] >= signal["profit_target"]
            if bar["open"] >= signal["profit_target"]:
                price, outcome = signal["profit_target"], "target"
            elif low_hit and (settings.stop_first or not target_hit or bar["open"] <= signal["stop_loss"]):
                price = min(bar["open"], signal["stop_loss"]) * (1 - settings.slippage_bps / 10000)
                outcome = "stop"
            elif target_hit:
                price, outcome = signal["profit_target"], "target"
            else:
                continue
            risk = entry - signal["stop_loss"]
            quantity = max(1, int(settings.paper_initial_equity * settings.risk_per_trade_pct / 100 / risk))
            net = (price - entry) * quantity - settings.fee * 2
            trades.append({"side": "sell", "realized_pnl": net, "reason": outcome, "initial_risk": risk * quantity})
            details.append({"ticker": signal["ticker"], "strategy": signal["strategy_name"], "entry_at": eligible[0]["at"],
                            "exit_at": bar["at"], "entry": entry, "exit": price, "outcome": outcome,
                            "return_r": net / (risk * quantity)})
            break
    return {"summary": trade_metrics(trades), "results": details, "signals_examined": len(signals)}
