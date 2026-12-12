import argparse
from os import getenv
from pathlib import Path

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from app.database import Store
from app.schemas import ResearchResult
from app.strategies.engine import indicators

from .intake import Inbox, RecordId, TradingPlan, submit_research_result
from .oauth import OAuthConfig, OAuthTokenVerifier
from .research import Interval, Limit, Research, Symbol

UI_URI = "ui://trading-research/dashboard.html"
UI_PATH = Path(__file__).with_name("ui") / "dist" / "index.html"
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


def open_store(database_url=None):
    store = Store(database_url or getenv("TRADING_MCP_DATABASE_URL", "sqlite:///./data/trading_mcp.db"))
    store.migrate()
    return store


def create_server(store=None, host="127.0.0.1", port=8080, enable_submissions=False, oauth=None):
    if oauth is not None and enable_submissions:
        raise ValueError("OAuth-protected MCP is read-only")
    research = Research(store or open_store())
    inbox = Inbox(research.store)
    server = FastMCP("Personal Trading Research", host=host, port=port, stateless_http=True,
                     json_response=True,
                     auth=oauth.auth_settings() if oauth else None,
                     token_verifier=OAuthTokenVerifier(oauth) if oauth else None,
                     instructions="All data is simulated. Signals are research candidates. "
                     "Use the persistent event queue to identify new information worth analyzing.")

    @server.resource(UI_URI, name="Trading Research Dashboard", mime_type="text/html;profile=mcp-app",
                     meta={"ui": {"csp": {}}, "openai/widgetDescription": "Interactive simulated trading research dashboard"})
    def dashboard():
        return UI_PATH.read_text(encoding="utf-8")

    @server.tool(structured_output=True, annotations=READ_ONLY, meta={"ui": {"resourceUri": UI_URI}, "openai/outputTemplate": UI_URI})
    def get_market_overview() -> dict[str, object]:
        """Open the interactive dashboard with simulated market, strategy, and paper portfolio data."""
        series = research.series()
        regime = research.regime()
        sectors = research.sectors(series)
        return research.result(
            regime=regime, watchlist=[research.snapshot(ticker) for ticker in research.settings.watchlist],
            themes=research.themes(sectors), candidates=research.scan(series, sectors, regime["regime"]),
            portfolio=research.portfolio(), events=research.records("ResearchTask", status="manual"),
            plans=inbox.list(),
            chart={"ticker": "NVDA", "bars": [bar.model_dump(mode="json")
                                             for bar in research.bars("NVDA", "1d", 35)]},
        )

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_stock_snapshot(ticker: Symbol) -> dict[str, object]:
        """Get the simulated price, bar time and most recent five-minute change for a US symbol."""
        return research.result(**research.snapshot(ticker))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_historical_bars(ticker: Symbol, interval: Interval = "1d", limit: Limit = 40) -> dict[str, object]:
        """Get ascending, completed, simulated OHLCV candles for a US symbol."""
        return research.result(ticker=ticker, interval=interval,
                               bars=[bar.model_dump(mode="json") for bar in research.bars(ticker, interval, limit)])

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_technical_indicators(ticker: Symbol) -> dict[str, object]:
        """Calculate EMA, ATR, breakout, VWAP and relative volume from simulated five-minute bars."""
        return research.result(ticker=ticker, interval="5m",
                               indicators=indicators(research.bars(ticker, "5m", 78), research.settings))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_market_regime() -> dict[str, object]:
        """Classify the simulated Nasdaq benchmark using its completed daily moving averages."""
        return research.result(benchmark="QQQ", **research.regime())

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def scan_market() -> dict[str, object]:
        """Scan the mock watchlist for setups and four deterministic strategy families."""
        series = research.series()
        regime = research.regime()["regime"]
        return research.result(regime=regime, candidates=research.scan(series, research.sectors(series), regime))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_sector_strength() -> dict[str, object]:
        """Rank tracked sector ETFs by twenty-session relative performance versus QQQ."""
        return research.result(sectors=research.sectors(research.series()))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_active_themes() -> dict[str, object]:
        """Show simulated sector-based themes and associated symbols."""
        return research.result(themes=research.themes(research.sectors(research.series())))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_pending_events(limit: Limit = 30) -> dict[str, object]:
        """Read pending manual research tasks from the persistent queue."""
        return research.result(events=research.records("ResearchTask", limit, "manual"))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_daily_research(limit: Limit = 30) -> dict[str, object]:
        """Read saved research reports. This tool does not generate AI analysis."""
        return research.result(reports=research.records("ResearchReport", limit))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_portfolio() -> dict[str, object]:
        """Read the internal paper ledger and current positions."""
        return research.result(**research.portfolio())

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_trade_history(limit: Limit = 30) -> dict[str, object]:
        """Read historical paper fills."""
        return research.result(fills=research.records("Fill", limit))

    @server.tool(structured_output=True, annotations=READ_ONLY)
    def get_plan_status(plan_id: str) -> dict[str, object]:
        """Read an existing paper plan by identifier."""
        return research.result(plan=inbox.status(plan_id))

    if enable_submissions:
        write_hints = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

        @server.tool(structured_output=True, annotations=write_hints)
        def submit_research(task_id: RecordId, event_id: RecordId, result: ResearchResult) -> dict[str, object]:
            """Save user-authorized ChatGPT research for a pending simulated event."""
            return research.result(report=submit_research_result(research.store, task_id, event_id, result))

        @server.tool(structured_output=True, annotations=write_hints)
        def submit_trading_plan(plan: TradingPlan) -> dict[str, object]:
            """Queue a user-authorized, unvalidated paper plan for independent engine review."""
            return research.result(plan=inbox.submit(plan))

    return server


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="Start the simulated Trading Research MCP server")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--enable-submissions", action="store_true", help="Allow local stdio research and paper plan intake")
    parser.add_argument("--local-http", action="store_true", help="Allow unauthenticated loopback HTTP for local tests only")
    args = parser.parse_args()
    if args.enable_submissions and args.transport != "stdio":
        parser.error("Submissions require local stdio")
    if args.local_http and (args.transport != "streamable-http" or args.host not in {"127.0.0.1", "::1"}):
        parser.error("--local-http requires Streamable HTTP bound to a loopback IP")
    oauth = None
    if args.transport == "streamable-http" and not args.local_http:
        try:
            oauth = OAuthConfig()
        except ValidationError as exc:
            fields = ", ".join("TRADING_MCP_OAUTH_" + error["loc"][0].upper() for error in exc.errors())
            parser.error(f"Missing or invalid OAuth configuration: {fields}")
    server = create_server(host=args.host, port=args.port, enable_submissions=args.enable_submissions, oauth=oauth)
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
