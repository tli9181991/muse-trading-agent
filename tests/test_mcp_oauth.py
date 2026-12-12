import asyncio
import json
import os
from subprocess import run
import sys
from time import time

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt

from trading_mcp.oauth import OAuthConfig, READ_SCOPE
from trading_mcp.server import create_server, open_store


def test_remote_mcp_oauth(tmp_path, monkeypatch):
    config = OAuthConfig(
        issuer="https://issuer.example/",
        jwks_url="https://issuer.example/.well-known/jwks.json",
        resource_url="https://trading.example/mcp",
        allowed_subject="owner",
    )
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    unrelated_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))
    public_key.update(kid="test-key", alg="RS256", use="sig")
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda _: {"keys": [public_key]})

    def token(key=signing_key, key_id="test-key", **overrides):
        claims = {"iss": str(config.issuer), "aud": str(config.resource_url), "sub": "owner",
                  "scope": READ_SCOPE, "exp": int(time()) + 300, **overrides}
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": key_id})

    async def check():
        server = create_server(open_store(f"sqlite:///{tmp_path / 'oauth.db'}"), oauth=config)
        app = server.streamable_http_app()
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8080",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client:
            metadata = await client.get("/.well-known/oauth-protected-resource/mcp")
            assert metadata.status_code == 200
            assert metadata.json()["resource"] == str(config.resource_url)
            assert metadata.json()["authorization_servers"] == [str(config.issuer)]
            assert metadata.json()["scopes_supported"] == [READ_SCOPE]

            async def call(method, params, bearer=None):
                headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
                return await client.post("/mcp", headers=headers,
                                         json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

            params = {"name": "get_market_overview", "arguments": {}}
            missing = await call("tools/call", params)
            assert missing.status_code == 401
            assert 'resource_metadata="https://trading.example/.well-known/oauth-protected-resource/mcp"' in (
                missing.headers["WWW-Authenticate"]
            )

            for invalid in [
                "invalid-token", token(key=unrelated_key), token(key_id="unknown"), token(aud="https://other.example/mcp"),
                token(iss="https://other.example/"), token(sub="someone-else"), token(exp=int(time()) - 1),
            ]:
                assert (await call("tools/call", params, invalid)).status_code == 401
            assert (await call("tools/call", params, token(scope="other:read"))).status_code == 403
            result = await call("tools/call", params, token())
            assert result.status_code == 200
            assert result.json()["result"]["structuredContent"]["simulated"] is True
            tools = (await call("tools/list", {}, token())).json()["result"]["tools"]
            assert len(tools) == 13 and all(tool["annotations"]["readOnlyHint"] for tool in tools)

    asyncio.run(check())


def test_cli_requires_oauth_for_remote_http():
    clean_env = {key: value for key, value in os.environ.items() if not key.startswith("TRADING_MCP_OAUTH_")}
    clean_env["PYTHON_DOTENV_DISABLED"] = "1"
    command = [sys.executable, "-m", "trading_mcp.server", "--transport", "streamable-http"]
    missing = run(command, env=clean_env, capture_output=True, text=True, timeout=15)
    assert missing.returncode == 2 and "Missing or invalid OAuth configuration" in missing.stderr
    exposed = run([*command, "--local-http", "--host", "0.0.0.0"], env=clean_env,
                  capture_output=True, text=True, timeout=15)
    assert exposed.returncode == 2 and "requires Streamable HTTP bound to a loopback IP" in exposed.stderr
