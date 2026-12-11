# Architecture and limitations

The API and scheduler share a WAL-backed SQLite database. Streamlit reads and writes through the API. A versioned migration initializes the schema. The scheduler uses the XNYS exchange calendar for market-hours checks and Hong Kong time for daily research. Monitoring acquires a durable lease, collects data outside the write transaction, then writes market state, events, proposals and metering atomically. A separate research loop claims queued jobs with retry and recovery metadata. Manual Muse tasks stay in the queue until an external result arrives.

Tables have stable IDs, status and timestamp indexes, and JSON payloads. Foreign keys cover core research, theme, proposal, order and evaluation links. Use UTC timestamps for storage and choose New York or Hong Kong for dashboard watchlists and event tables.

Strategy qualification receives completed candles. Momentum 6–1 is the close 21 sessions ago divided by the close 126 sessions ago, less one. Sector ranks compare trailing 20-session returns with QQQ and five-session-old ranks. Providers supply corporate-action adjustments where available. The optional Gateway adapter currently uses TRADES bars, so split-sensitive research requires independent validation. The baseline strategies are experimental.

The paper simulator accepts long-only market and limit entries. A new order becomes eligible at the opening of a later recorded candle. Market fills add configurable slippage. Limit fills cap entry price at the limit. Protective stops fill at the worse of the stop and opening price, plus sell slippage. Targets fill at the target price. Stop-first is the default when both thresholds occur in an ambiguous candle. For an intrabar limit fill the simulator can apply a touched stop but defers a same-candle target. After-hours and sub-bar liquidity are outside the simulator. An unavailable fresh quote can delay a protective exit. Paper risk sizing charges configured entry fees and limits exposure without leverage.

Point-in-time forward evaluation marks a discovery at the first session close at or after discovery. It records only horizons for which complete bars exist. Replay treats each signal as an independent trade plan and omits portfolio constraints, so its aggregate metrics are a research diagnostic. Paper metrics reflect the stored internal fills.

## Remaining scope

- Extend news grouping beyond title and event matching with optional local embeddings and calibrated credibility. Retain event revisions with deferred rerouting and related-event batch consolidation.
- Schedule the weekly review and extend provider attribution beyond observed forward outcomes. Distinguish model estimates and actual costs where providers return billing figures.
- Move high-volume candle reads to composite indexes and add database archival, a health dashboard with dedicated agent heartbeats, and deterministic connector recovery runbooks.
- Expand settings controls for news provider changes and model roles. Notification delivery deduplicates attempts and leaves failures in the database for inspection.
- Verify signed-in IB Gateway, Qwen and Gemini adapters with authorized accounts. Inspect official IBKR tool discovery with read-only authorization before enabling any MCP market-data adapter.
- Add corporate-action-aware historical data, granular time-series cache, and walk-forward tests before drawing conclusions from results.
- Add authentication, authorization and operator audit controls before any remote deployment.