# REST API

Use `GET /docs` to inspect request shapes and response examples, or `GET /openapi.json` to generate a client.

| Area | Read routes | Write routes |
|---|---|---|
| Market | `/health`, `/market/regime`, `/market/watchlist`, `/market/quotes`, `/market/bars`, `/themes`, `/themes/{theme_id}`, `/events` | |
| Research | `/research/tasks`, `/research/reports`, `/research/tasks/{task_id}/export`, `/research/arena/{arena_id}` | `POST /research/trigger`, `POST /research/import`, `POST /research/tasks/{task_id}/arena` |
| Paper | `/signals`, `/portfolio`, `/orders`, `/trades`, `/trade-proposals` | `POST /trade-proposals/{proposal_id}/approve`, `POST /trade-proposals/{proposal_id}/reject`, `POST /orders/{order_id}/cancel`, `POST /positions/{ticker}/close` |
| Agents and risk | `/agents/status`, `/settings`, `/usage`, `/evaluation`, `/evaluation/replay`, `/evaluation/weekly` | `POST /monitoring/start`, `POST /monitoring/stop`, `POST /monitoring/run-once`, `POST /risk/kill-switch`, `PUT /settings` |

Paper approval accepts an `order_type` of `market` or `limit` and a `limit_price` for limit orders. The kill switch accepts an `enabled` boolean. Daily import accepts a completed ISO market-session date with a structured `result`. Manual import uses a matching task ID and event ID. Validation errors use HTTP 422. Conflicting state transitions use HTTP 409. A risk-rejected proposal returns its record with the deterministic rejection reason.