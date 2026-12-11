from datetime import datetime
from math import floor, isfinite

from app.services.clock import NY, is_open


def portfolio(repo, settings, now):
    positions = repo.list("Position", limit=None, status="open")
    fills = repo.list("Fill", limit=None)
    cash = settings.paper_initial_equity + sum(f["cash_delta"] for f in fills)
    market_value = sum(p["quantity"] * p["mark"] for p in positions)
    orders = repo.list("Order", limit=None, status="pending")
    equity = cash + market_value
    session_day = now.astimezone(NY).date()
    snapshots = repo.list("PortfolioSnapshot", limit=None)
    previous = next((s["equity"] for s in snapshots if s["session"] < session_day.isoformat()),
                    settings.paper_initial_equity)
    return {"cash": cash, "equity": equity, "positions": positions, "orders": orders,
            "realized_pnl": sum(f["realized_pnl"] for f in fills),
            "unrealized_pnl": sum(p["quantity"] * (p["mark"] - p["entry"]) for p in positions),
            "open_risk": sum(max(0, p["entry"] - p["stop_loss"]) * p["quantity"] for p in positions),
            "buying_power": cash - sum(o["reserved_cash"] for o in orders if o["side"] == "buy"),
            "daily_pnl": equity - previous, "prior_equity": previous}


class RiskEngine:
    def validate(self, repo, signal, settings, now, price=None, skip_order=None):
        ticker = signal["ticker"]
        entry = price if price is not None else signal["entry_zone"][0]
        stop = signal["stop_loss"]
        quote = repo.get("MarketQuote", ticker)
        balances = portfolio(repo, settings, now)
        regime = (repo.get("MarketSession", "current") or {}).get("regime", "UNKNOWN")
        open_positions = balances["positions"]
        entries = [order for order in balances["orders"] if order["side"] == "buy" and order["id"] != skip_order]
        risk = entry - stop
        stamp = datetime.fromisoformat(quote["timestamp"]) if quote and quote.get("timestamp") else None
        signal_age = (now - datetime.fromisoformat(signal["signal_timestamp"])).total_seconds()
        if settings.kill_switch:
            return 0, "kill_switch"
        if settings.pause_proposals:
            return 0, "entries_paused"
        if not is_open(now) or not settings.entry_start_time <= now.astimezone(NY).time() < settings.entry_end_time:
            return 0, "entry_window_closed"
        if regime != "RISK_ON":
            return 0, "market_regime"
        if (not stamp or not quote.get("fresh") or not 0 <= (now - stamp).total_seconds() <= settings.max_data_age_seconds
                or not 0 <= signal_age <= settings.max_data_age_seconds):
            return 0, "stale_data"
        if any(p["ticker"] == ticker for p in [*open_positions, *entries]):
            return 0, "duplicate_exposure"
        if len(open_positions) + len(entries) >= settings.max_positions:
            return 0, "position_limit"
        if balances["daily_pnl"] <= -balances["prior_equity"] * settings.max_daily_loss_pct / 100:
            return 0, "daily_loss_limit"
        if not isfinite(entry) or not 0 < stop < entry < signal["profit_target"] or entry > signal["entry_zone"][1]:
            return 0, "invalid_entry_price"
        equity = balances["equity"]
        sector = signal["sector"]
        sector_used = sum(p["quantity"] * p["mark"] for p in open_positions if p["sector"] == sector)
        sector_used += sum(o["reserved_cash"] for o in entries if o["sector"] == sector)
        available = balances["cash"] - sum(o["reserved_cash"] for o in entries) - settings.fee
        residual_risk = equity * settings.max_open_risk_pct / 100 - balances["open_risk"]
        residual_risk -= sum(o["reserved_risk"] for o in entries)
        caps = {"buying_power": available / entry, "position_value": equity * settings.max_position_pct / 100 / entry,
                "sector_concentration": (equity * settings.max_sector_pct / 100 - sector_used) / entry,
                "portfolio_open_risk": residual_risk / risk,
                "trade_risk": (equity * settings.risk_per_trade_pct / 100 - settings.fee) / risk}
        binding = min(caps, key=caps.get)
        size = max(0, floor(caps[binding]))
        return size, None if size else binding
