"""OAuth protected resource configuration for remote MCP clients."""

import jwt
from anyio import to_thread
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

READ_SCOPE = "trading:read"


class OAuthConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRADING_MCP_OAUTH_")

    issuer: AnyHttpUrl
    jwks_url: AnyHttpUrl
    resource_url: AnyHttpUrl
    allowed_subject: str = Field(min_length=1)

    @field_validator("issuer", "jwks_url", "resource_url")
    @classmethod
    def https_url(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if url.scheme != "https" or any((url.username, url.password, url.query, url.fragment)):
            raise ValueError("Use an HTTPS URL without credentials, query, or fragment")
        return url

    @field_validator("resource_url")
    @classmethod
    def mcp_resource(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if url.path != "/mcp":
            raise ValueError("The public resource URL must end in /mcp")
        return url

    @field_validator("allowed_subject")
    @classmethod
    def subject_is_present(cls, subject: str) -> str:
        if not subject.strip() or subject != subject.strip():
            raise ValueError("Use the exact, non-empty subject from the access token")
        return subject

    def auth_settings(self) -> AuthSettings:
        return AuthSettings(
            issuer_url=self.issuer,
            resource_server_url=self.resource_url,
            validate_token_resource=True,
            required_scopes=[READ_SCOPE],
        )


class OAuthTokenVerifier:
    def __init__(self, config: OAuthConfig):
        self.config = config
        self.jwks = jwt.PyJWKClient(str(config.jwks_url), timeout=5, lifespan=300)

    async def verify_token(self, token: str) -> AccessToken | None:
        return await to_thread.run_sync(self._verify, token)

    def _verify(self, token: str) -> AccessToken | None:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str) or not header["kid"]:
                return None
            # Use the cached JWKS so arbitrary key IDs cannot force repeated refreshes.
            keys = self.jwks.get_signing_keys()
            key = self.jwks.match_kid(keys, header["kid"])
            if key is None:
                return None
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"],
                issuer=str(self.config.issuer), audience=str(self.config.resource_url),
                options={"require": ["iss", "aud", "exp", "sub"]},
            )
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            return None

        if claims["sub"] != self.config.allowed_subject:
            return None
        scope = claims.get("scope")
        if not isinstance(scope, str):
            return None
        client = claims.get("client_id") or claims.get("azp") or claims["sub"]
        return AccessToken(
            token=token, client_id=str(client), subject=claims["sub"],
            scopes=scope.split(), expires_at=int(claims["exp"]), resource=str(self.config.resource_url),
        )
