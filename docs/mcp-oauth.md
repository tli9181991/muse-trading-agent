# Protect the remote MCP server with OAuth

The MCP server uses the SDK's protected-resource metadata and bearer-token middleware. An external authorization server handles sign-in and issues access tokens. The MCP server accepts RS256 JWT access tokens with its public MCP URL as the audience, a future expiration, the `trading:read` scope, and the configured owner's exact subject. The HTTP tools remain read-only. Local stdio does not use OAuth.

## Configure the authorization server

1. Choose a stable public HTTPS URL, such as a named Cloudflare Tunnel with a hostname you control. Use the full URL ending in `/mcp` as the OAuth protected resource identifier. A Quick Tunnel can verify connectivity, but a change to its hostname also changes the OAuth audience.
2. In your authorization server, register that exact identifier as a resource/API. Configure it to issue RS256 JWT access tokens with that resource in the `aud` claim, and grant the resource scope `trading:read` to the account you will use. Confirm that the provider's ChatGPT-compatible authorization flow binds the token to this resource, including handling the MCP client's resource indicator where required.
3. Configure an authorization-code client with PKCE. If ChatGPT exposes client credentials fields for your provider, register the callback URL displayed by ChatGPT and provide the matching client ID and any required secret there. If your setup relies on dynamic registration, use a provider that supports the registration flow ChatGPT uses. Allow OAuth discovery through the issuer's public metadata. Copy the exact subject identifier the provider issues to your user for this client/resource.
4. Copy the issuer and JWKS URL from your provider's published metadata. Add these settings to the ignored root `.env`. Keep any OAuth client secret in the ChatGPT configuration or your provider's secret store.

```dotenv
TRADING_MCP_OAUTH_ISSUER=https://login.example.com/
TRADING_MCP_OAUTH_JWKS_URL=https://login.example.com/.well-known/jwks.json
TRADING_MCP_OAUTH_RESOURCE_URL=https://trading.example.com/mcp
TRADING_MCP_OAUTH_ALLOWED_SUBJECT=your-exact-provider-subject
```

## Switch the ChatGPT app to OAuth

Stop the previous unauthenticated tunnel and MCP process. On Windows, start the updated server from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
.\.venv\Scripts\python.exe -m trading_mcp.server --transport streamable-http
```

Route your public hostname to `http://127.0.0.1:8080`. If your proxy rewrites the upstream Host header, use `127.0.0.1:8080`. Forward both `/mcp` and `/.well-known/oauth-protected-resource/mcp`. The SDK publishes the issuer and required scope in that metadata and returns its public URL in the unauthenticated challenge.

In ChatGPT, update or recreate the custom app using the public MCP URL and **OAuth**. Complete sign-in as the allowed user and call `get_market_overview`. Verify that the dashboard loads and that changing a chart symbol can call `get_historical_bars`.

An unauthenticated MCP POST should return HTTP 401 with a `WWW-Authenticate` challenge. The protected-resource metadata endpoint is intentionally public. A valid token that lacks `trading:read` should return HTTP 403. If an approved account still receives HTTP 401, compare the provider-issued access token's issuer, audience, expiry, and subject to your configuration without pasting the token into a chat or online decoder.

[Model Context Protocol authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization) · [OpenAI Apps SDK authentication guide](https://developers.openai.com/apps-sdk/build/auth)
