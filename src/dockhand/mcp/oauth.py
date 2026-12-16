"""OAuth's web addresses for the MCP server (decision 0031).

The MCP library supplies the standard OAuth addresses and their checks:

- /.well-known/oauth-protected-resource/mcp: says which authorization server signs people
  in for /mcp (the address a 401 from /mcp points to)
- /.well-known/oauth-authorization-server: lists the addresses below
- /register: an app registers itself (dynamic client registration)
- /authorize: the app sends the person's browser here; checks the app, the redirect address,
  the scope and the PKCE challenge
- /token: swaps a code (checking the PKCE secret and redirect address) or a refresh token
  for new keys
- /revoke: the app disconnects

What it cannot know is where Dockhand keeps things and how a person signs in. That is the
"provider" below: each method is one small step, kept in accounts/oauth.py, run on a worker
thread because the database calls block. /authorize ends by sending the browser to the
website's Allow page (/connect), which signs the person in and records Allow or Deny
(api/oauth.py).

Every app is treated as a public client: anyone can register one, so a client secret would
prove nothing. What protects a connection is PKCE (only the app that started the request
can swap its code), the exact redirect address registered, codes and refresh tokens that
work once, and the person seeing the app's name and that address before clicking Allow.
"""

from collections.abc import Callable
from urllib.parse import urlsplit

import anyio.to_thread
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl, ConfigDict, TypeAdapter
from starlette.routing import Router
from starlette.types import Receive, Scope, Send

from dockhand.accounts import oauth
from dockhand.api.db import connect_auth
from dockhand.api.settings import LOCAL_HOSTS, Settings

# The paths the library's routes answer on; main.py sends each of them here
PATHS = (
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/mcp",
    "/register",
    "/authorize",
    "/token",
    "/revoke",
)

MAX_NAME_LENGTH = 100

# Addresses kept exactly as written: OAuth compares the issuer as text, so "http://host" must
# not become "http://host/"
_URL = TypeAdapter(AnyHttpUrl, config=ConfigDict(url_preserve_empty_path=True))


def _redirect_allowed(uri: str) -> bool:
    """An app may only send people back to an https address, or to this computer (an app
    such as Claude Code listens on a local port), never to a plain-http site."""
    parts = urlsplit(uri)
    if parts.fragment or parts.username or parts.password:
        return False
    if parts.scheme == "https":
        return bool(parts.hostname)
    host = f"[{parts.hostname}]" if parts.hostname and ":" in parts.hostname else parts.hostname
    return parts.scheme == "http" and host in LOCAL_HOSTS


def _same_resource(a: str, b: str) -> bool:
    return a.rstrip("/") == b.rstrip("/")


class DockhandProvider:
    """Where the library's OAuth addresses keep and find things, for one set of settings."""

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _run(self, work: Callable, *args):
        def in_thread():
            with connect_auth(self.settings.auth_database_url) as conn:
                return work(conn, *args)

        return await anyio.to_thread.run_sync(in_thread)

    def _client(self, found: oauth.Client) -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id=found.client_id,
            client_name=found.client_name,
            redirect_uris=[AnyUrl(u) for u in found.redirect_uris],
            # A public client (see the module notes); "none" is a method name, not a secret
            token_endpoint_auth_method="none",  # noqa: S106
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            scope=oauth.SCOPE,
        )

    # --- Clients

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if len(client_id) > 100:
            return None
        found = await self._run(oauth.load_client, client_id)
        return self._client(found) if found else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not 1 <= len(uris) <= 5 or not all(len(u) <= 500 and _redirect_allowed(u) for u in uris):
            raise RegistrationError(
                "invalid_redirect_uri",
                "Give 1 to 5 redirect addresses, each https or on this computer (localhost).",
            )
        name = (client_info.client_name or "").strip()[:MAX_NAME_LENGTH] or "An unnamed app"
        try:
            await self._run(oauth.register_client, client_info.client_id, name, uris)
        except oauth.Busy:
            raise RegistrationError(
                "invalid_client_metadata", "Too many apps registered lately; try again later."
            ) from None

    # --- /authorize: record the request, send the browser to the Allow page

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        resource = self.settings.mcp_url
        if params.resource and not _same_resource(params.resource, resource):
            raise AuthorizeError("invalid_target", "Tokens here work only for Dockhand's /mcp.")
        state = params.state
        if state is not None and len(state) > 500:
            raise AuthorizeError("invalid_request", "The state is too long.")
        try:
            key = await self._run(
                oauth.start_request,
                client.client_id,
                str(params.redirect_uri),
                params.redirect_uri_provided_explicitly,
                params.code_challenge,
                state,
                params.scopes or [oauth.SCOPE],
                resource,
            )
        except oauth.Busy:
            raise AuthorizeError("temporarily_unavailable", "Try again later.") from None
        return construct_redirect_uri(f"{self.settings.web_url}/connect", request=key)

    # --- /token: codes and refresh tokens

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        grant = await self._run(oauth.load_grant, authorization_code, "code")
        if grant is None or grant.client_id != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=grant.scopes,
            expires_at=grant.expires_at.timestamp(),
            client_id=grant.client_id,
            code_challenge=grant.code_challenge,
            redirect_uri=AnyUrl(grant.redirect_uri),
            redirect_uri_provided_explicitly=grant.redirect_uri_explicit,
            resource=grant.resource,
            subject=grant.grant_number,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        return await self._swap(authorization_code.code, "code")

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        if not refresh_token.startswith(oauth.REFRESH_PREFIX):
            return None
        grant = await self._run(oauth.load_grant, refresh_token, "refresh")
        if grant is None or grant.client_id != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=grant.client_id,
            scopes=grant.scopes,
            expires_at=int(grant.expires_at.timestamp()),
            resource=grant.resource,
            subject=grant.grant_number,
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        return await self._swap(refresh_token.token, "refresh")

    async def _swap(self, secret: str, kind: str) -> OAuthToken:
        try:
            keys = await self._run(oauth.swap, secret, kind)
        except oauth.KeyReused:
            raise TokenError("invalid_grant", "Already used; the connection is revoked.") from None
        except LookupError:
            raise TokenError("invalid_grant", "Unknown, expired or revoked.") from None
        return OAuthToken(
            access_token=keys.access_token,
            expires_in=keys.expires_in,
            scope=" ".join(keys.scopes),
            refresh_token=keys.refresh_token,
        )

    # --- /revoke

    async def load_access_token(self, token: str) -> AccessToken | None:
        grant = await self._run(oauth.load_access, token)
        if grant is None:
            return None
        return AccessToken(
            token=token,
            client_id=grant.client_id,
            scopes=grant.scopes,
            expires_at=int(grant.expires_at.timestamp()),
            resource=grant.resource,
            subject=grant.grant_number,
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await self._run(oauth.revoke_by_key, token.token)


def _router(settings: Settings) -> Router:
    issuer = _URL.validate_python(settings.oauth_issuer)
    routes = create_auth_routes(
        DockhandProvider(settings),
        issuer_url=issuer,
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[oauth.SCOPE], default_scopes=[oauth.SCOPE]
        ),
        revocation_options=RevocationOptions(enabled=True),
    )
    resource = create_protected_resource_routes(
        resource_url=_URL.validate_python(settings.mcp_url),
        authorization_servers=[issuer],
        scopes_supported=[oauth.SCOPE],
        resource_name="Dockhand",
    )
    # Some apps look for the resource's description without the /mcp on the end
    bare = create_protected_resource_routes(
        resource_url=issuer,
        authorization_servers=[issuer],
        scopes_supported=[oauth.SCOPE],
        resource_name="Dockhand",
    )
    return Router(routes=[*routes, *resource, *bare])


class OAuthEndpoints:
    """The ASGI app behind the OAuth paths. Builds the library's routes for the current
    settings (tests switch settings), once per set of settings."""

    def __init__(self, settings: Callable[[], Settings]):
        self.settings = settings
        self._routers: dict[Settings, Router] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        settings = self.settings()
        router = self._routers.get(settings)
        if router is None:
            router = self._routers[settings] = _router(settings)
        await router(scope, receive, send)


def resource_metadata_url(settings: Settings) -> str:
    """Where an app finds how to sign in for /mcp (named in a 401 from /mcp)."""
    return f"{settings.oauth_issuer}/.well-known/oauth-protected-resource/mcp"
