# Personal AI Trading Agent v0.1

A local US-equity research workstation with a durable event queue, deterministic strategies and risk checks, and an internal paper ledger. The default data and model responses are simulated. All orders and fills are internal paper records.

## ChatGPT MCP app

The Personal Trading Research app runs the existing deterministic US equity strategies against simulated data. The official MCP Python SDK serves local stdio and Streamable HTTP. The MCP Apps dashboard exposes eight interactive views in compatible clients. The default app offers thirteen read-only tools, with optional local research and paper-plan intake. Interactive analysis happens in ChatGPT without a separate model API key.

See the [MCP installation guide](docs/mcp-installation.md), [compatibility report](docs/chatgpt-compatibility.md), and [example payloads](examples).

## Quick start

With Python 3.11 or later, run from this directory.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m scripts.migrate
```

Start each service in its own terminal in this directory. On macOS/Linux, substitute `.venv/bin/python`.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
.\.venv\Scripts\python.exe -m app.scheduler
.\.venv\Scripts\python.exe -m streamlit run dashboard/main.py
```

Open [the dashboard](http://127.0.0.1:8501) and [interactive API documentation](http://127.0.0.1:8000/docs).

For Docker Compose v2.24 or later, run `docker compose up --build` and use the same addresses. Compose starts the API, worker, and dashboard with health checks. The named data volume holds SQLite. The default environment needs no credentials. Copy `.env.example` to `.env` if you need startup overrides.

## Walk through the demo

1. Open **Agent Control Center**, choose **breaking**, and run a monitoring cycle. On a fresh database this steps through the 10:00 New York simulation bar, creates a material news event and offers a quantitative breakout proposal.
2. Open **Research Center**, download the manual task and copy its prompt into Muse. For an offline demonstration use the sample payload below, replacing both IDs with the exported values. Upload the JSON through the import form.
3. Open **Paper Trading**, approve a pending market proposal, then run a **momentum** cycle. The following eligible candle supplies the simulated fill. Run **stop** or **target** to test protective management. Use a fresh demo database to repeat the walkthrough independently.
4. Use **duplicate** to exercise deduplication, **classification** to queue lightweight mock research, and **Process one queued research task** if the worker is stopped. Use **stale** and **missing** to exercise freshness checks. Choose **transition** as the first cycle on a fresh database to inspect regime rejections. Set both the deep task cap and emergency reserve to zero before running **budget**. The **connector** scenario exercises collection failure while the quantitative cycle continues.
5. Generate a daily report and open **Theme Radar**. Forward returns appear after the relevant completed sessions are available.

```json
{
  "task_id": "replace-with-exported-task-id",
  "event_id": "replace-with-exported-event-id",
  "provider": "muse-manual",
  "result": {
    "report": "Simulated workflow response.",
    "evidence": ["Synthetic guidance event"],
    "counterarguments": ["Independent corroboration is unavailable."],
    "confidence": 0.2,
    "missing_data": ["Actual guidance"],
    "sources": []
  }
}
```

The dashboard's demo cycle assigns a persistent virtual clock. Starting a replay pauses the worker's wall-clock monitoring for that database. The research worker still processes queued tasks. A clock-free database follows the XNYS schedule. Use a separate database path for each experiment and each data provider.

Generate a standalone simulated dataset with `python -m scripts.demo breaking --whole-session`. It defaults to `data/demo_replay.db`. Set `DATABASE_URL=sqlite:///./data/demo_replay.db` in the API and worker environments to view it. Select an empty path to replay with fresh state.

## Configuration

Dashboard settings validate before committing to SQLite. Startup defaults come from environment variables and `.env`. The settings record takes precedence after it is saved. Provider credentials and provider selection remain server-side startup settings. Set a conservative blended `ESTIMATED_COST_PER_1M_TOKENS` before enabling a paid adapter. The research worker reserves estimated token and dollar usage before each request. Input and output limits imply estimates. Provider usage fields remain nullable.

The default New York entry window is 09:30–11:00. Portfolio marks and protective paper exits continue through the session when entries are paused or the kill switch is enabled. The kill switch is checked again at approval and fill time. Users explicitly enable automatic paper orders through settings. The settings page also exposes watchlist mappings, risk limits, strategy thresholds and research routing weights.

## Optional providers

See [provider integration details](docs/providers.md) for Qwen, Gemini, IB Gateway, IBKR MCP, RSS and Muse setup and verification status. Demo with mock data should use the default provider settings. External research switches are off by default. Keep a separate database for live market data.

## Tests and operation

Run `python -m pytest -q` from this directory. Run `python -m scripts.smoke` for a temporary local API, worker and dashboard check. The suite uses temporary databases and simulated providers. Run `python -m scripts.migrate` to apply schema versions. The services also migrate during startup. The REST API is documented in [API routes](docs/api.md) and serves a versioned OpenAPI schema at `/openapi.json`.

If the dashboard reports an API failure, check `/health` and the API port. For a blank demo, manually run a monitoring cycle or start the scheduler. An empty trades table is expected until an approved order gets an eligible candle. Stale and closed-session data cannot open positions. For persistent SQLite lock failures, ensure each application process points at the same local database and inspect the worker logs.

## Security and scope

Local bindings are the default. The API has no remote-user authentication. Keep the services local or on the private Compose network and keep `.env` outside source control. Store SQLite on a local disk or Docker volume. The broker adapter requests data through a read-only connection.

See [architecture, limitations and roadmap](docs/architecture.md) for fill assumptions and current coverage.