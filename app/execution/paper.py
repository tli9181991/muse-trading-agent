from datetime import datetime


from app.risk.engine import RiskEngine
from app.services.clock import iso
from app.services.notifications import DashboardNotificationProvider


def approve(repo, proposal, settings, now, kind="market", price=None):
    if proposal["status"] != "pending":
        raise ValueError("Proposal is no longer pending")
    if kind == "limit" and price is None:
        raise ValueError("Limit orders require a limit price")
    signal = repo.get("StrategySignal", proposal["signal_id"])
    risk_price = price if kind == "limit" else signal["entry_zone"][1]
    size, reason = RiskEngine().validate(repo, signal, settings, now, risk_price)
    if reason:
        return repo.put("TradeProposal", proposal["id"], proposal["at"], {**proposal, "reason": reason}, "rejected")
    order = {"ticker": signal["ticker"], "signal_id": signal["id"], "sector": signal["sector"],
             "quantity": min(size, proposal["quantity"]), "side": "buy", "type": kind, "limit_price": price}
    order["reserved_cash"] = order["quantity"] * risk_price + settings.fee
    order["reserved_risk"] = order["quantity"] * (risk_price - signal["stop_loss"])
    repo.put("Order", proposal["id"], iso(now), order, "pending")
    return repo.put("TradeProposal", proposal["id"], proposal["at"], proposal, "approved")


def request_close(repo, ticker, now):
    position = repo.get("Position", ticker)
    if not position or position["status"] != "open":
        raise ValueError("No open position")
    key = f"close:{position['entry_order_id']}"
    existing = repo.get("Order", key)
    if existing and existing["status"] == "pending":
        return existing
    return repo.put("Order", key, iso(now), {"ticker": ticker, "side": "sell", "type": "market",
                    "quantity": position["quantity"], "reserved_cash": 0}, "pending")


def sell(repo, position, bar, price, reason, settings, order=None):
    key = order["id"] if order else f"{reason}:{position['entry_order_id']}"
    if not order:
        order = {"ticker": position["ticker"], "side": "sell", "type": reason, "quantity": position["quantity"]}
    price *= 1 - settings.slippage_bps / 10000 if reason != "target" else 1
    quantity = position["quantity"]
    cash_delta = quantity * price - settings.fee
    repo.put("Order", key, order.get("at", iso(bar.timestamp)), order, "filled")
    repo.put("Fill", key, iso(bar.timestamp), {"ticker": position["ticker"], "side": "sell", "price": price,
             "quantity": quantity, "fee": settings.fee, "cash_delta": cash_delta, "reason": reason,
             "realized_pnl": cash_delta - quantity * position["entry"] - position["entry_fee"],
             "initial_risk": position["initial_risk"], "strategy": position["strategy"],
             "regime": position["regime"]})
    repo.put("Position", position["ticker"], iso(bar.timestamp), {**position, "mark": price}, "closed")
    if reason == "stop":
        DashboardNotificationProvider(repo).send(f"stop:{key}", f"Paper stop filled for {position['ticker']}",
                                                 "warning", bar.timestamp)
    for pending in repo.list("Order", status="pending"):
        if pending["ticker"] == position["ticker"] and pending["side"] == "sell":
            repo.put("Order", pending["id"], pending["at"], pending, "canceled")


def protective(repo, position, bar, settings):
    low_hit = bar.low <= position["stop_loss"]
    target_hit = bar.high >= position["profit_target"]
    if bar.open >= position["profit_target"]:
        sell(repo, position, bar, position["profit_target"], "target", settings)
    elif low_hit and (not target_hit or settings.stop_first or bar.open <= position["stop_loss"]):
        sell(repo, position, bar, min(bar.open, position["stop_loss"]), "stop", settings)
    elif target_hit:
        sell(repo, position, bar, position["profit_target"], "target", settings)
    else:
        repo.put("Position", position["ticker"], iso(bar.timestamp), {**position, "mark": bar.close}, "open")


def process_bar(repo, ticker, bar, settings, now, bar_minutes=5, allow_entries=True):
    from datetime import timedelta

    start = bar.timestamp - timedelta(minutes=bar_minutes)
    position = repo.get("Position", ticker)
    pending = [o for o in repo.list("Order", limit=None, status="pending")
               if o["ticker"] == ticker and start >= datetime.fromisoformat(o["at"])]
    if position and position["status"] == "open" and bar.timestamp > datetime.fromisoformat(position["at"]):
        close_order = next((o for o in pending if o["side"] == "sell"), None)
        if close_order:
            sell(repo, position, bar, bar.open, "manual", settings, close_order)
        else:
            protective(repo, position, bar, settings)
    for order in pending:
        if order["side"] != "buy" or not allow_entries:
            continue
        signal = repo.get("StrategySignal", order["signal_id"])
        entry = bar.open * (1 + settings.slippage_bps / 10000)
        if order["type"] == "limit":
            if bar.low > order["limit_price"]:
                _, reason = RiskEngine().validate(repo, signal, settings, now, order["limit_price"], order["id"])
                if reason:
                    repo.put("Order", order["id"], order["at"], {**order, "reason": reason}, "rejected")
                continue
            entry = min(entry, order["limit_price"])
        size, reason = RiskEngine().validate(repo, signal, settings, now, entry, order["id"])
        if reason or size < order["quantity"]:
            repo.put("Order", order["id"], order["at"], {**order, "reason": reason or "size_changed"}, "rejected")
            continue
        quantity = order["quantity"]
        position = {"ticker": ticker, "sector": signal["sector"], "quantity": quantity,
                    "entry": entry, "mark": bar.close, "stop_loss": signal["stop_loss"],
                    "profit_target": signal["profit_target"], "entry_fee": settings.fee,
                    "entry_order_id": order["id"], "initial_risk": quantity * (entry - signal["stop_loss"]),
                    "strategy": signal["strategy_name"], "regime": signal["market_regime"]}
        repo.put("Order", order["id"], order["at"], order, "filled")
        repo.put("Fill", order["id"], iso(bar.timestamp), {"ticker": ticker, "side": "buy", "price": entry,
                 "quantity": quantity, "fee": settings.fee, "cash_delta": -quantity * entry - settings.fee,
                 "realized_pnl": 0})
        repo.put("Position", ticker, iso(bar.timestamp), position, "open")
        if order["type"] == "market" or bar.open <= order["limit_price"]:
            protective(repo, position, bar, settings)
        elif bar.low <= position["stop_loss"]:
            sell(repo, position, bar, position["stop_loss"], "stop", settings)


def propose(repo, signal, settings, now):
    if repo.get("StrategySignal", signal["signal_id"]):
        return
    size, reason = RiskEngine().validate(repo, signal, settings, now)
    signal["validation_status"] = "rejected" if reason else "validated"
    signal["reason"] = reason
    repo.put("StrategySignal", signal["signal_id"], iso(now), signal, signal["validation_status"])
    proposal = repo.put("TradeProposal", signal["signal_id"], iso(now),
                        {"signal_id": signal["signal_id"], "ticker": signal["ticker"],
                         "quantity": size, "reason": reason}, "rejected" if reason else "pending")
    if not reason:
        DashboardNotificationProvider(repo).send(f"proposal:{signal['signal_id']}",
                                                 f"Paper proposal created for {signal['ticker']}", "info", now)
    if not reason and settings.enable_automatic_paper_trading:
        approve(repo, proposal, settings, now)
