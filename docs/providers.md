# Provider integration

| Provider | Mode | Status |
|---|---|---|
| Mock prices, news and AI | demo | Local simulation |
| RSS | opt-in | RSS/Atom collection with source timestamps |
| HTTP news and search | opt-in | Requires an authorized gateway returning the Article schema |
| Qwen | opt-in | OpenAI-compatible adapter, requires an authorized account and configured models |
| Gemini | opt-in | OpenAI-compatible adapter, requires an authorized account and configured model |
| Muse Personal Agent | manual or mock | JSON request and validated response workflow |
| IB Gateway | read-only opt-in | Requires local Gateway and entitled data |
| IBKR MCP | demo | Historical market data tools require further verification |

Qwen uses `QWEN_API_KEY`, `QWEN_BASE_URL`, `QWEN_CLASSIFIER_MODEL` and `QWEN_RESEARCH_MODEL`. Set the base URL for the account's region and set `enable_qwen` after configuring the API rate estimate and budget. Gemini uses `GEMINI_API_KEY` and `GEMINI_MODEL`. The automatic fallback switch authorizes an enabled paid provider for a deep task. Live credentials and paid calls are required to verify either adapter end to end. Use a model that supports JSON object responses. [Qwen structured output](https://www.alibabacloud.com/help/en/model-studio/qwen-structured-output) · [Gemini OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai)

Email and Telegram notification delivery are disabled by default. Configure the SMTP or Telegram destination variables in `.env` and enable the corresponding notification setting when you want the worker to send alerts. The worker records unsuccessful delivery attempts. These channels require a credentialed verification run.

For IB Gateway, install the optional dependency with `python -m pip install -r requirements-broker.txt`, start Gateway in paper mode, enable socket clients and read-only API, and confirm stock market-data entitlements. Configure `APP_MODE=research`, `MARKET_DATA_PROVIDER=ib_gateway`, `IB_HOST`, `IB_PORT`, `IB_CLIENT_ID`, `IB_PAPER_ACCOUNT` and `IB_MARKET_DATA_TYPE`. The adapter uses filtered TRADES data from TWS and uses completed bars as quote proxies. Prices may be delayed by the entitlement and timeouts surface as failed cycles. [IBKR historical data FAQ](https://www.interactivebrokers.com/support/faq/content/obtain-historical-data-via-api-28236420)

IBKR publishes an official MCP endpoint with brokerage-hosted authentication and per-account consent. The public documentation describes access to portfolio and order information. This prototype has no authenticated tool listing that verifies the required historical and intraday market-data capabilities. Selecting the MCP provider enables only labeled demo data and fails outside demo mode. [IBKR AI Hub](https://portal.interactivebrokers.com/en/trading/ai-hub.php) · [IBKR setup and consent](https://www.interactivebrokers.com/support/faq/content/connecting-ibkr-account-ai-platform-1437187133)

Meta documents Muse through its apps and WhatsApp, with subscription plans for additional usage. The official materials reviewed did not establish a Personal Agent subscription API, email trigger or connector invocation for this application. The manual workflow exports a bounded evidence packet, schema and correlation IDs. The Research Center validates returned JSON and associates it with the original task. [Muse capabilities](https://ai.meta.com/muse/) · [Muse subscriptions](https://www.meta.com/hu-hu/help/subscriptions/1021145227643680/)