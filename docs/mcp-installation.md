# Install Personal Trading Research

## Local build

Use Python 3.11 or newer and Node.js 22 or newer. Run these commands from the repository root.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-mcp.txt
npm --prefix trading_mcp/ui ci
npm --prefix trading_mcp/ui run build
.venv/bin/python -m trading_mcp.monitor --once
```

The last command seeds one significant simulated event. It creates `data/trading_mcp.db` as needed. The MCP server also initializes this SQLite database if it is absent. Set `TRADING_MCP_DATABASE_URL` in the process environment or an ignored root `.env` to choose another SQLite database. No API credentials are required. The default market replay is January 5, 2026 at 15:00 UTC with synthetic completed bars. The portfolio starts with $15,000 in simulated cash and an empty ledger.

## Local MCP

Configure the MCP host to run the following command over stdio with the repository root as its working directory.

```sh
.venv/bin/python -m trading_mcp.server
```

Call `get_market_overview` from a host that supports MCP Apps to render the dashboard. A compatible client can read the structured result even without an Apps renderer. The dashboard covers market overview, themes, watchlist, candles, strategy signals, paper positions, the research queue, and plan status.

## Remote MCP and ChatGPT

```sh
.venv/bin/python -m trading_mcp.server --transport streamable-http
```

The local endpoint is `http://127.0.0.1:8080/mcp`. For an account with custom app creation available, deploy a test instance to a reachable HTTPS endpoint. In ChatGPT's Apps settings, enable developer mode if it is available, create a custom app with the HTTPS `/mcp` URL, and select it in a conversation. Ask to open the simulated market overview. Validate availability and rendering in the actual account. [OpenAI connection guide](https://developers.openai.com/apps-sdk/deploy/connect-chatgpt)

The HTTP prototype has no per-user authentication. Use a dedicated synthetic database for any public deployment. Keep personal portfolios, private research, credentials, and plan intake on a private instance. A private remote deployment needs verified host-compatible authorization before it carries personal data.

## Monitoring and research

Run `.venv/bin/python -m trading_mcp.monitor` as a separate five-minute polling service. The prototype detects a simulated breakout with elevated volume and a material mock news event. Repeated polls deduplicate the replay and keep a single task in SQLite. Extend the provider and detector before applying this service to live data.

In an interactive ChatGPT conversation, ask for `get_pending_events` and ask for analysis only if there is a new event. Ask ChatGPT to separate observed facts, hypotheses, counterarguments, and missing evidence. The backend computes setups, relative strength, volume, market regime, and strategy signals without model calls. The subscription is used through the ChatGPT conversation and is never used as a backend credential.

To submit research or a plan, start a trusted local stdio client with `--enable-submissions`. Use the IDs returned by `get_pending_events` in [examples/research.json](../examples/research.json). The [plan example](../examples/trading-plan.json) is specific to the sample replay clock. Its price levels are illustrative. A current-clock engine will see its replay timestamps as expired.

## Independent paper engine

Give the trusted external process access to the same local SQLite database using OS permissions. The process can import `trading_mcp.intake.Inbox` and `EngineReview`, or use the CLI.

```sh
.venv/bin/python -m trading_mcp.engine pending
.venv/bin/python -m trading_mcp.engine review PLAN_ID review.json
```

The external application must derive fresh quotes, check trigger and regime rules independently, determine position sizing, and apply all risk limits before considering any paper action. Store its decision as `paper_validated` or `rejected`, a `reason`, and the five Boolean checks `entry_conditions`, `market_regime`, `position_sizing`, `risk_limits`, and `data_freshness`. The inbox enforces plan schema, immutable IDs, idempotent retries, and expiry for positive reviews. The SDK interface records the engine's attestation. The engine must independently enforce the checks it attests to. There is no order-placement tool or automatic execution from the inbox.

## Data providers

The research service accepts the existing `MarketDataProvider` interface. The MCP configuration uses the built-in mock adapter. The existing application contains a read-only Interactive Brokers Gateway adapter for historical data. Gateway connectivity, market-data permissions, and event-loop integration with the MCP process need a separate paper-account test. The existing legacy IBKR MCP demo class produces mock data and is not a real integration. No official IBKR MCP or Futu/Moomoo adapter is configured until its capabilities and authentication can be verified.

## Docker

```sh
docker build -f Dockerfile.mcp -t trading-mcp .
docker run --rm -p 127.0.0.1:8080:8080 -v trading-mcp-data:/opt/trading/data trading-mcp
```

On a managed network with a private root CA, provide the trusted CA bundle with the Docker build option `--secret id=registry_ca,src=/path/to/trusted-ca-bundle.pem`. The image contains the dashboard bundle and runs the HTTP server as an unprivileged user. Run the monitor as a distinct container using the same volume and an entrypoint override of `python -m trading_mcp.monitor`.

## Tests

```sh
.venv/bin/python -m pytest -q
npm --prefix trading_mcp/ui test
```

The browser test uses Chromium at `/usr/bin/chromium`. Set `CHROMIUM` or `PYTHON` if your paths differ. The test verifies the embedded app protocol with a local test host. See [the compatibility report](chatgpt-compatibility.md) for the status of ChatGPT-specific testing.
