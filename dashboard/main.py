import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st


API = os.getenv("API_URL", "http://127.0.0.1:8000")
PAGES = ["Market Overview", "Theme Radar", "Intraday Monitor", "Research Center", "Strategy Signals",
         "Paper Trading", "Agent Control Center", "Token and Cost Analytics", "Alpha Research and Backtesting", "Settings"]

st.set_page_config(page_title="Personal Trading Agent", page_icon="📈", layout="wide")
st.sidebar.title("Trading Agent")
page = st.sidebar.radio("Workspace", PAGES, key="workspace", label_visibility="collapsed")
zone = st.sidebar.selectbox("Display timezone", ["America/New_York", "Asia/Hong_Kong"])
if st.sidebar.button("Refresh"):
    st.rerun()


def request(path, method="GET", body=None):
    response = httpx.request(method, API + path, json=body, timeout=60)
    if response.is_error:
        raise ValueError(str(response.json().get("detail", response.status_code)))
    return response.json()


def action(label, path, body=None, method="POST"):
    if st.button(label, key=path + label):
        try:
            result = request(path, method, body)
            st.toast(f"{label} · {result.get('status', 'saved')}")
            st.rerun()
        except (httpx.HTTPError, ValueError) as exc:
            st.error(str(exc))


def table(items, columns=None):
    if not items:
        st.caption("No records yet")
        return
    frame = pd.DataFrame(items)
    if columns:
        frame = frame[[column for column in columns if column in frame.columns]]
    for column in ("at", "timestamp", "published_at", "discovered_at", "signal_timestamp"):
        if column in frame:
            frame[column] = pd.to_datetime(frame[column], utc=True, errors="coerce", format="mixed").dt.tz_convert(zone)
    description = ", ".join(str(column).replace("_", " ") for column in frame.columns[:6])
    st.dataframe(frame, width="stretch", hide_index=True, alt=f"{page} records showing {description}")


def chart(data, x, y, alt):
    if data is not None and len(data):
        st.plotly_chart(px.line(data, x=x, y=y, template="plotly_dark"), width="stretch", alt=alt)


def metric_row(values):
    for column, (label, value) in zip(st.columns(len(values)), values):
        column.metric(label, value)


def money(value):
    return f"${value:,.2f}"


st.title(page)
try:
    health = request("/health")
    st.caption(("SIMULATED MARKET DATA" if health["mode"] == "demo" else "RESEARCH MODE") + "  /  PAPER EXECUTION")
    if page == "Market Overview":
        market, account = request("/market/regime"), request("/portfolio")
        themes, agents = request("/themes"), request("/agents/status")
        metric_row([("Market regime", market["regime"]), ("US session", "Open" if market["is_open"] else "Closed"),
                    ("Paper equity", money(account["equity"])), ("Daily PnL", money(account["daily_pnl"]))])
        metric_row([("Active themes", sum(t["lifecycle_stage"] not in {"fading", "invalidated"} for t in themes)),
                    ("Emerging", sum(t["lifecycle_stage"] == "emerging" for t in themes)),
                    ("Scheduler", "Heartbeat recorded" if agents["worker"] else "Waiting"),
                    ("Fresh quotes", sum(q["fresh"] for q in request("/market/quotes")))])
        st.subheader("QQQ trend")
        data = pd.DataFrame(request("/market/bars?ticker=QQQ"))
        if not data.empty:
            data["SMA50"] = data.close.rolling(50).mean()
            data["SMA200"] = data.close.rolling(200).mean()
            chart(data, "at", ["close", "SMA50", "SMA200"], "QQQ closes and 50- and 200-session averages")
        st.subheader("Sector relative strength")
        table([{"sector": k, **v} for k, v in market.get("sectors", {}).items()])
    elif page == "Theme Radar":
        themes = request("/themes")
        table(themes, ["theme_name", "lifecycle_stage", "relevance_score", "confidence", "candidate_tickers"])
        if themes:
            names = {row["id"]: row["theme_name"] for row in themes}
            key = st.selectbox("Theme", names, format_func=names.get)
            detail = request(f"/themes/{key}")
            st.write(detail["theme"]["evidence"])
            st.write(detail["theme"]["counterarguments"])
            for label in ("events", "research", "evaluations"):
                with st.expander(label.title()):
                    table(detail[label])
    elif page == "Intraday Monitor":
        st.write("Watchlist", ", ".join(request("/market/watchlist")))
        runs = request("/agents/status")["run_history"]
        successful = next((r for r in runs if r["agent"] == "intraday" and r["status"] == "success"), None)
        if successful:
            st.caption("Last successful cycle " + str(datetime.fromisoformat(successful["at"]).astimezone(ZoneInfo(zone))))
        table(request("/market/quotes"), ["ticker", "price", "change_5m", "relative_volume", "vwap", "ema9",
                                          "ema20", "atr", "breakout", "fresh", "latency_seconds", "timestamp"])
        st.subheader("Event feed")
        table(request("/events"), ["at", "title", "tickers", "category", "score"])
    elif page == "Research Center":
        action("Generate daily report", "/research/trigger")
        for report in request("/research/reports"):
            label = f"{report.get('market_session') or report['at']} · {report['provider']} · {report['status']}"
            with st.expander(label):
                st.markdown(report["report"])
                st.json({k: report[k] for k in ["evidence", "sources", "confidence", "missing_data", "counterarguments"]})
        tasks = request("/research/tasks")
        table(tasks, ["at", "provider", "mode", "status", "event_id", "reason", "attempts"])
        if tasks:
            with st.expander("Selected research comparison"):
                task_id = st.selectbox("Evidence packet", [task["id"] for task in tasks])
                providers = st.multiselect("Comparison providers", ["qwen", "gemini", "muse"], default=["qwen", "gemini"])
                if providers and st.button("Queue comparison"):
                    comparison = request(f"/research/tasks/{task_id}/arena", "POST", {"providers": providers})
                    st.session_state["arena_id"] = comparison["arena_id"]
                if st.session_state.get("arena_id"):
                    st.json(request(f"/research/arena/{st.session_state['arena_id']}"))
        pending = [task["id"] for task in tasks if task["status"] == "manual"]
        if pending:
            chosen = st.selectbox("Manual research task", pending)
            packet = request(f"/research/tasks/{chosen}/export")
            st.download_button("Download research request", json.dumps(packet, indent=2), "research-request.json")
            st.code(packet["prompt"], language=None)
        with st.form("research-import"):
            upload = st.file_uploader("Research response JSON", type="json")
            if st.form_submit_button("Validate and import") and upload:
                try:
                    result = request("/research/import", "POST", json.load(upload))
                    st.success(f"Imported {result['id']}")
                except (ValueError, httpx.HTTPError) as exc:
                    st.error(str(exc))
    elif page == "Strategy Signals":
        data = request("/signals")
        allowed = st.multiselect("Strategies", ["Momentum", "Sector Leader", "Sector Rotation", "Stage Change"],
                                 default=["Momentum", "Sector Leader", "Sector Rotation", "Stage Change"])
        table([s for s in data if s["strategy_name"] in allowed],
              ["signal_timestamp", "ticker", "strategy_name", "setup_type", "entry_zone", "stop_loss",
               "profit_target", "reward_risk_ratio", "market_regime", "validation_status", "reason"])
    elif page == "Paper Trading":
        account = request("/portfolio")
        metric_row([(label, money(account[key])) for label, key in
                    [("Cash", "cash"), ("Equity", "equity"), ("Realized PnL", "realized_pnl"),
                     ("Unrealized PnL", "unrealized_pnl"), ("Open risk", "open_risk")]])
        chart(list(reversed(account["snapshots"])), "session", "equity", "Paper equity at the end of each session")
        st.subheader("Trade proposals")
        proposals = request("/trade-proposals")
        table(proposals)
        for proposal in proposals:
            if proposal["status"] != "pending":
                continue
            key = proposal["id"]
            with st.expander(f"{proposal['ticker']} · {proposal['quantity']} shares · {key[:8]}"):
                kind = st.selectbox("Entry order", ["market", "limit"], key=key)
                limit = st.number_input("Limit price", min_value=.01, key=key + "limit") if kind == "limit" else None
                action("Approve paper order", f"/trade-proposals/{key}/approve", {"order_type": kind, "limit_price": limit})
                action("Reject proposal", f"/trade-proposals/{key}/reject")
        st.subheader("Open positions")
        table(account["positions"])
        for position in account["positions"]:
            action(f"Close {position['ticker']}", f"/positions/{position['ticker']}/close")
        st.subheader("Orders")
        orders = request("/orders")
        table(orders)
        for order in orders:
            if order["status"] == "pending":
                action(f"Cancel {order['ticker']} · {order['id'][:8]}", f"/orders/{order['id']}/cancel")
        st.subheader("Trade journal")
        table(request("/trades"))
    elif page == "Agent Control Center":
        agents = request("/agents/status")
        settings = request("/settings")
        action("Stop monitoring" if agents["monitoring"] else "Start monitoring",
               "/monitoring/stop" if agents["monitoring"] else "/monitoring/start")
        action("Release new-entry kill switch" if settings["kill_switch"] else "Activate new-entry kill switch",
               "/risk/kill-switch", {"enabled": not settings["kill_switch"]})
        action("Resume proposals" if settings["pause_proposals"] else "Pause proposals", "/settings",
               {**settings, "pause_proposals": not settings["pause_proposals"]}, "PUT")
        action("Generate daily report", "/research/trigger")
        scenario = "normal"
        if health["mode"] == "demo":
            scenario = st.selectbox("Demo scenario", ["normal", "momentum", "rotation", "selloff", "volume", "stale",
                                     "missing", "holiday", "transition", "breaking", "duplicate", "classification",
                                     "budget", "connector", "stop", "target"])
        action("Run monitoring cycle", "/monitoring/run-once", {"scenario": scenario})
        if health["mode"] == "demo":
            action("Process one queued research task", "/demo/research-step")
        st.subheader("Provider status")
        st.json({k: v for k, v in agents.items() if k not in {"run_history", "notifications"}})
        st.subheader("Run history")
        table(agents["run_history"])
        st.subheader("Notifications")
        table(agents["notifications"])
    elif page == "Token and Cost Analytics":
        usage = request("/usage")
        records = usage["records"]
        metric_row([("Monitoring cycles", usage["monitoring_cycles"]), ("Research attempts", len(records)),
                    ("Cycles without new research", usage["skipped_ai"]), ("News duplicates", usage["news_duplicates"])])
        st.caption("Illustrative baseline assumes one model invocation per monitoring cycle. Recorded attempts include mock research.")
        st.plotly_chart(px.bar(x=["Continuous polling baseline", "Recorded research attempts"],
                              y=[usage["monitoring_cycles"], len(records)], labels={"x": "Workflow", "y": "Requests"},
                              template="plotly_dark"), width="stretch",
                        alt="Recorded research attempts compared with one assumed request per monitoring cycle")
        st.subheader("Provider and model usage")
        table(usage["by_provider_model"])
        daily = usage["daily"]
        metric_row([("Deep tasks today", f"{daily['deep_tasks']} / {daily['routine_deep_limit']}"),
                    ("Estimated daily cost", money(daily["estimated_cost"]) if daily["estimated_cost"] is not None else "Unavailable"),
                    ("Accepted task results", daily["accepted_task_results"])])
        with st.expander("Research attempts"):
            table(records)
    elif page == "Alpha Research and Backtesting":
        results = request("/evaluation")
        st.caption("Forward evaluation uses completed sessions following discovery. Paper-trade statistics are simulated.")
        st.write(results["trades"])
        st.write(results["breakdown"])
        table(results["forward_returns"])
        if st.button("Generate weekly review"):
            st.json(request("/evaluation/weekly"))
        if st.button("Replay recorded signals"):
            replay = request("/evaluation/replay")
            st.write(replay["summary"])
            table(replay["results"])
        with st.expander("Historical signal journal"):
            table(request("/signals"))
    else:
        config = request("/settings")
        with st.form("settings"):
            text = st.text_area("Application configuration", json.dumps(config, indent=2), height=480)
            if st.form_submit_button("Validate and save"):
                try:
                    request("/settings", "PUT", json.loads(text))
                    st.success("Settings saved")
                except (httpx.HTTPError, ValueError) as exc:
                    st.error(str(exc))
except (httpx.HTTPError, ValueError) as exc:
    st.error(f"Trading Agent API unavailable or request failed. {exc}")
