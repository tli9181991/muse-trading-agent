import asyncio
import json
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
import uvicorn

from trading_mcp.server import UI_PATH, UI_URI, create_server, open_store

ROOT = Path(__file__).resolve().parents[1]
READ_TOOLS = {
    "get_market_overview", "get_stock_snapshot", "get_historical_bars", "get_technical_indicators",
    "get_market_regime", "scan_market", "get_sector_strength", "get_active_themes",
    "get_pending_events", "get_daily_research", "get_portfolio", "get_trade_history",
    "get_plan_status",
}


@asynccontextmanager
async def connect_http(store):
    server = create_server(store)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        service = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), log_level="warning"))
        task = asyncio.create_task(service.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not service.started:
                    if task.done():
                        await task
                        raise RuntimeError("MCP HTTP failed to start")
                    await asyncio.sleep(0.02)
            url = f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"
            async with streamable_http_client(url) as (read, write, _):
                yield read, write
        finally:
            service.should_exit = True
            await task


@pytest.mark.parametrize("transport", ["stdio", "streamable-http"])
def test_read_only_plugin(tmp_path, transport):
    url = f"sqlite:///{tmp_path / 'prototype.db'}"

    async def check():
        params = StdioServerParameters(command=sys.executable, args=["-m", "trading_mcp.server"],
                                       cwd=ROOT, env={**os.environ, "TRADING_MCP_DATABASE_URL": url})
        connection = stdio_client(params) if transport == "stdio" else connect_http(open_store(url))
        async with connection as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools.keys() == READ_TOOLS
            assert all(tool.annotations.readOnlyHint for tool in tools.values())
            assert tools["get_market_overview"].meta["ui"]["resourceUri"] == UI_URI
            assert (await client.list_resources()).resources[0].mimeType == "text/html;profile=mcp-app"
            if UI_PATH.is_file():
                resource = (await client.read_resource(UI_URI)).contents[0]
                assert "SIMULATED DATA" in resource.text
            for name in sorted(READ_TOOLS):
                args = {"ticker": "NVDA"} if "ticker" in tools[name].inputSchema["properties"] else {}
                if name == "get_plan_status":
                    args["plan_id"] = "unknown"
                result = await client.call_tool(name, args)
                assert not result.isError, (name, result)
                data = result.structuredContent
                assert data["simulated"] is True
                if name == "get_market_overview":
                    assert len(data["chart"]["bars"]) == 35 and len(data["watchlist"]) == 3
                if name == "get_market_regime":
                    assert data["regime"] in {"RISK_ON", "RISK_OFF", "TRANSITION"}
                if name == "get_technical_indicators":
                    assert data["indicators"]["breakout"] and data["indicators"]["relative_volume"] > 1.5
                if name == "get_portfolio":
                    assert data["equity"] == 15000 and data["positions"] == []
                if name == "get_active_themes":
                    assert any("NVDA" in theme["tickers"] for theme in data["themes"])
                if name == "scan_market":
                    nvda = next(row for row in data["candidates"] if row["ticker"] == "NVDA")
                    assert "Breakout" in nvda["setups"] and nvda["volume_confirmed"]
            result = await client.call_tool("get_historical_bars", {"ticker": "XOM", "interval": "15m", "limit": 2})
            bars = result.structuredContent["bars"]
            assert len(bars) == 2 and bars[0]["timestamp"] < bars[1]["timestamp"]
            assert (await client.call_tool("get_historical_bars", {"ticker": "NVDA", "limit": 1000})).isError

    asyncio.run(check())


def test_monitor_intake_and_independent_paper_review(tmp_path):
    from trading_mcp.intake import EngineReview, Inbox, TradingPlan
    from trading_mcp.monitor import poll
    from trading_mcp.research import REPLAY_TIME

    url = f"sqlite:///{tmp_path / 'intake.db'}"
    store = open_store(url)
    assert poll(store)["queued"] == 1
    assert poll(store)["queued"] == 0

    async def check():
        params = StdioServerParameters(command=sys.executable,
                                       args=["-m", "trading_mcp.server", "--enable-submissions"],
                                       cwd=ROOT, env={**os.environ, "TRADING_MCP_DATABASE_URL": url})
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            assert {tool.name for tool in (await client.list_tools()).tools} == READ_TOOLS | {
                "submit_research", "submit_trading_plan"
            }
            events = (await client.call_tool("get_pending_events")).structuredContent["events"]
            assert len(events) == 1 and events[0]["packet"]["technical_evidence"]["breakout"]
            submission = {"task_id": events[0]["id"], "event_id": events[0]["event_id"], "result": {
                "report": "Synthetic breakout review", "evidence": ["Mock guidance event"],
                "counterarguments": ["Synthetic prices"], "sources": [], "missing_data": ["Live quotes"],
                "confidence": 0.3,
            }}
            assert not (await client.call_tool("submit_research", submission)).isError
            assert not (await client.call_tool("submit_research", submission)).isError
            result = await client.call_tool("get_daily_research")
            assert len(result.structuredContent["reports"]) == 1
            assert (await client.call_tool("get_pending_events")).structuredContent["events"] == []
            plan = json.loads((ROOT / "examples" / "trading-plan.json").read_text())["plan"]
            assert (await client.call_tool("submit_trading_plan", {"plan": {**plan, "mode": "live"}})).isError
            for _ in range(2):
                result = await client.call_tool("submit_trading_plan", {"plan": plan})
                assert result.structuredContent["plan"]["status"] == "pending_validation"
            assert (await client.call_tool("submit_trading_plan", {"plan": {**plan, "rationale": "Changed"}})).isError
            return TradingPlan.model_validate(plan)

    plan = asyncio.run(check())
    inbox = Inbox(open_store(url))
    assert len(inbox.list()) == 1
    checks = {"decision": "paper_validated", "reason": "Simulated engine review",
              "entry_conditions": True, "market_regime": True, "position_sizing": True,
              "risk_limits": True, "data_freshness": True}
    with pytest.raises(ValueError, match="Every independent check"):
        EngineReview.model_validate({**checks, "data_freshness": False})
    review = EngineReview.model_validate(checks)
    with pytest.raises(ValueError, match="expiry window"):
        inbox.review(plan.plan_id, review, plan.expires_at)
    assert inbox.review(plan.plan_id, review, REPLAY_TIME)["status"] == "paper_validated"
    assert inbox.review(plan.plan_id, review, plan.expires_at)["status"] == "paper_validated"
    assert inbox.list(status="pending_validation") == []
