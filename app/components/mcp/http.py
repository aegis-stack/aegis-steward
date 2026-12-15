"""MCP over HTTP: the stdio server's tools, mounted in the webserver at
``/mcp`` for a client elsewhere. Every request carries an MCP token
(``Authorization: Bearer mcp_...``); no token, no tools. Its owner is who
the calls act for, and its scope is what they reach (``server._reach``).

A client given only the URL signs in by OAuth (``McpAuth``; how, in
``oauth``) and is handed a token like one made by hand.

No CORS: desktop and coding clients are not browsers. Not through the dev
tunnel, whose guard admits only the Plaid webhook.
"""

from fastmcp.server.auth import AccessToken, OAuthProvider
from fastmcp.server.http import StarletteWithLifespan
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings
from app.core.db import get_async_session
from app.core.tools import load_tools
from app.models.user import User
from app.services.shared.deps import get_owner_user_id, owner_is_admin
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import oauth, tokens
from .activity import record
from .server import build_server

PATH = "/mcp"
# How a client given the URL finds where to sign in (``discovery_routes``):
# served at the root, where the standard says it looks.
DISCOVERY = (
    f"/.well-known/oauth-authorization-server{PATH}",
    f"/.well-known/oauth-protected-resource{PATH}/",
)
# The app ``main.py`` mounted at PATH (``mount_app``), for the backend's
# lifespan hooks to run (``startup/mcp_lifespan.py``).
mounted: StarletteWithLifespan | None = None


# Where the Allow page is, in the webserver (``routes/mcp_connect.py``).
CONNECT = "/connect"


def public_url() -> str:
    """Where a client reaches /mcp: the app's public address."""
    return f"{settings.PUBLIC_BASE_URL}{PATH}"


class McpAuth(OAuthProvider):
    """The app as its own OAuth server for MCP clients, and the check of
    every request's token. A token resolves to whose it is, who its calls
    act for (whom that person's requests do, ``get_owner_user_id``) and the
    effects its scope reaches; a revoked or unknown one is refused (401),
    and so is one with no owner: made before auth was added, it was the
    operator's, and now a token is a person's."""

    def __init__(self) -> None:
        super().__init__(
            base_url=public_url(),
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=list(tokens.SCOPES),
                default_scopes=[tokens.DEFAULT_SCOPE],
            ),
            revocation_options=RevocationOptions(enabled=True),
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        async with get_async_session(read_only=True) as db:
            row = await tokens.resolve(db, token)
            owner = await db.get(User, row.user_id) if row and row.user_id else None
            if row is None or row.id is None or owner is None:
                return None
            admin = await owner_is_admin(db, row.user_id)
        if tokens.due(row):
            async with get_async_session() as db:
                await tokens.used(db, row.id)
        return AccessToken(
            token=token,
            # A signed-in client's own id: the SDK revokes a token only for it.
            client_id=row.client_id or f"mcp-token-{row.id}",
            scopes=sorted(tokens.SCOPES[row.scope]),
            claims={
                "id": row.id,
                "user_id": row.user_id,
                "acts_for": await get_owner_user_id(owner),
                "token": row.name,
                "admin": admin,
            },
        )

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with get_async_session(read_only=True) as db:
            return await oauth.client(db, client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        async with get_async_session() as db:
            await oauth.register(db, client_info)

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        return f"{CONNECT}/{await oauth.ask(client, params)}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        assert client.client_id is not None
        return await oauth.code(client.client_id, authorization_code)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if not await oauth.spend(authorization_code.code):
            raise TokenError("invalid_grant", "That code was already used")
        (scope,) = authorization_code.scopes
        assert authorization_code.subject is not None  # ``oauth.answer`` sets it
        async with get_async_session() as db:
            _, value = await tokens.create(
                db,
                int(authorization_code.subject),
                oauth.name_of(client),
                scope,
                client_id=client.client_id,
            )
        return OAuthToken(access_token=value, scope=scope)

    # ponytail: no refresh tokens (``oauth``); short-lived tokens add them here.
    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        return None

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        raise TokenError("invalid_grant", "Sign in again: tokens are not refreshed")

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        claims = getattr(token, "claims", None) or {}
        async with get_async_session() as db:
            await tokens.revoke(db, claims["id"], claims["user_id"])


def build_http_app() -> StarletteWithLifespan:
    """The app to mount at ``PATH``. Its lifespan must run inside the root
    app's (``app/integrations/main.py``): a mounted app's does not run on
    its own, and without it no session starts."""
    load_tools()
    server = build_server(settings.MCP_TOOLS, record=record, auth=McpAuth())
    return server.http_app(path="/", json_response=True)


def mount_app() -> StarletteWithLifespan:
    """A fresh app to mount at PATH, kept as ``mounted`` so the backend's
    startup hook runs its lifespan with the webserver's."""
    global mounted
    mounted = build_http_app()
    return mounted


class _Served:
    """An SDK route's app, unchanged, served as this module's: the twin
    places a route by its endpoint's module, and the SDK's is no part."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


def discovery_routes() -> list[Route]:
    """The ``DISCOVERY`` routes, to serve at the root."""
    return [
        Route(route.path, _Served(route.app), methods=route.methods)
        for route in McpAuth().get_well_known_routes("/")
    ]
