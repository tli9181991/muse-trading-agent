from datetime import datetime

import pandas as pd

from app.services.clock import NY, calendar, iso


def evaluate(repo, now):
    rows = repo.list("MarketBar", limit=None, status="1d")
    by_symbol = {}
    for row in rows:
        stamp = datetime.fromisoformat(row["at"])
        if stamp <= now:
            by_symbol.setdefault(row["ticker"], {})[stamp.astimezone(NY).date().isoformat()] = row
    settings = repo.settings()
    cal = calendar()
    for item in repo.list("ThemeStockMapping", limit=None):
        origin = datetime.fromisoformat(item["at"])
        start = cal.date_to_session(pd.Timestamp(origin.astimezone(NY).date()), direction="next")
        if cal.session_close(start) < origin:
            start = cal.next_session(start)
        ticker = item["ticker"]
        sector = settings.watchlist.get(ticker)
        symbols = (ticker, "QQQ", sector)
        key_date = start.date().isoformat()
        base, benchmark, sector_base = [by_symbol.get(s, {}).get(key_date) for s in symbols]
        if not base or not benchmark:
            continue
        for horizon in (1, 5, 10, 20):
            key = f"{item['id']}:{horizon}"
            if repo.get("AlphaEvaluation", key):
                continue
            end = cal.session_offset(start, horizon)
            if cal.session_close(end) > now:
                continue
            dates = [value.date().isoformat() for value in cal.sessions_in_range(cal.next_session(start), end)]
            track = [by_symbol.get(ticker, {}).get(day) for day in dates]
            closing = by_symbol.get("QQQ", {}).get(dates[-1])
            sector_close = by_symbol.get(sector, {}).get(dates[-1])
            if not all(track) or not closing:
                continue
            gain = track[-1]["close"] / base["close"] - 1
            repo.put("AlphaEvaluation", key, iso(now), {
                "theme_id": item["theme_id"], "ticker": ticker, "provider": item["provider"],
                "lifecycle_stage": item["lifecycle_stage"], "discovered_at": item["at"],
                "baseline_session": key_date, "end_session": dates[-1], "horizon": horizon,
                "forward_return": gain, "benchmark_relative": gain - (closing["close"] / benchmark["close"] - 1),
                "sector_relative": gain - (sector_close["close"] / sector_base["close"] - 1)
                if sector_close and sector_base else None,
                "mfe": max(x["high"] for x in track) / base["close"] - 1,
                "mae": min(x["low"] for x in track) / base["close"] - 1})


def trade_metrics(fills):
    completed = [f for f in fills if f["side"] == "sell"]
    wins = sum(f["realized_pnl"] > 0 for f in completed)
    count = len(completed)
    return {"completed_trades": count, "win_rate": wins / count if count else None,
            "net_expectancy_r": sum(f["realized_pnl"] / f["initial_risk"] for f in completed) / count if count else None,
            "stop_hit_rate": sum(f["reason"] == "stop" for f in completed) / count if count else None,
            "target_hit_rate": sum(f["reason"] == "target" for f in completed) / count if count else None}
