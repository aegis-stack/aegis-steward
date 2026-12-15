"""Signing a client in over MCP the way the protocol's clients do (OAuth):
given the URL alone, a client registers itself, sends the person to the
app's own sign-in and an Allow page, and trades the code that page hands
back for a token.

This module keeps what that takes: the clients that registered
(``McpClient``), the sign-ins waiting on a person's answer (``ask``), and
the one-time codes an Allow hands back (``answer``). An allowed sign-in
ends as an ordinary MCP token (``tokens``), so it is revoked, listed and
recorded like one made by hand, and like one it never expires: no refresh
tokens. ``http.McpAuth`` is the OAuth server these back; the Allow page is
``web_frontend/routes/mcp_connect.py`` (at ``http.CONNECT``).
"""

from dataclasses import dataclass
import secrets
import time
from urllib.parse import urlsplit

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.cache import get_cache
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull

from .models.clients import McpClient
from .tokens import DEFAULT_SCOPE, SCOPES

# A person has this long to answer the Allow page, and the client this long
# to trade the code it is handed.
ASK_TTL = 600
CODE_TTL = 300
_ASK = "mcp:ask:"
_CODE = "mcp:code:"
_SPENT = "mcp:spent:"
LOOPBACK = ("localhost", "127.0.0.1", "::1")


@dataclass(frozen=True)
class Ask:
    """A sign-in waiting on a person: which client, the scopes it may be
    given (those it asked for, or the default), and where it sends them back."""

    id: str
    client_id: str
    client_name: str
    scopes: list[str]
    params: AuthorizationParams

    @property
    def back(self) -> str:
        """The host Allow sends the browser to, as its registration named
        it: a person can tell a stranger by it."""
        return urlsplit(str(self.params.redirect_uri)).netloc

    @property
    def local(self) -> bool:
        """Whether Allow sends the browser to this computer (an agent's own
        listener, the usual case), so the page need not show an address."""
        return urlsplit(str(self.params.redirect_uri)).hostname in LOOPBACK

    @property
    def origin(self) -> str:
        """``back`` with its scheme: what the Allow page's form may reach."""
        return f"{urlsplit(str(self.params.redirect_uri)).scheme}://{self.back}"


def name_of(info: OAuthClientInformationFull) -> str:
    """What a client is called, to a person: its name, else its id."""
    return info.client_name or info.client_id or "MCP client"


async def client(db: AsyncSession, client_id: str) -> OAuthClientInformationFull | None:
    """The client registered as ``client_id``, or None."""
    row = await db.get(McpClient, client_id)
    return OAuthClientInformationFull.model_validate_json(row.info) if row else None


async def register(db: AsyncSession, info: OAuthClientInformationFull) -> None:
    """Keep a client that registered itself; the caller commits."""
    # ponytail: registration is open (the standard's way) and a client is
    # kept for good; prune ones never signed in for if the table grows.
    assert info.client_id is not None  # the SDK's handler gives it one
    db.add(McpClient(client_id=info.client_id, info=info.model_dump_json()))


async def ask(info: OAuthClientInformationFull, params: AuthorizationParams) -> str:
    """Hold a client's sign-in for a person's answer; its id. The SDK has
    kept the scopes to those the client registered, out of ``SCOPES``."""
    held = {
        "client_id": info.client_id,
        "client_name": name_of(info),
        # In SCOPES' order: the first is the page's primary button.
        "scopes": [s for s in SCOPES if s in (params.scopes or [DEFAULT_SCOPE])],
        "params": params.model_dump(mode="json"),
    }
    ask_id = secrets.token_urlsafe(24)
    await get_cache().set(_ASK + ask_id, held, ttl=ASK_TTL)
    return ask_id


async def asked(ask_id: str) -> Ask | None:
    """The sign-in ``ask_id`` holds, or None once answered or expired."""
    held = await get_cache().get(_ASK + ask_id)
    if held is None:
        return None
    return Ask(
        id=ask_id,
        client_id=held["client_id"],
        client_name=held["client_name"],
        scopes=held["scopes"],
        params=AuthorizationParams.model_validate(held["params"]),
    )


async def answer(held: Ask, user_id: int, scope: str | None) -> str:
    """Where the browser goes once ``user_id`` answered: back to the client
    with a one-time code for ``scope``, or told it was denied (None)."""
    await get_cache().invalidate(_ASK + held.id)
    params = held.params
    back = str(params.redirect_uri)
    if scope is None:
        return construct_redirect_uri(back, error="access_denied", state=params.state)
    code = AuthorizationCode(
        code=secrets.token_urlsafe(32),
        scopes=[scope],
        expires_at=time.time() + CODE_TTL,
        client_id=held.client_id,
        code_challenge=params.code_challenge,
        redirect_uri=params.redirect_uri,
        redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
        resource=params.resource,
        subject=str(user_id),
    )
    await get_cache().set(_CODE + code.code, code.model_dump(mode="json"), ttl=CODE_TTL)
    return construct_redirect_uri(back, code=code.code, state=params.state)


async def code(client_id: str, value: str) -> AuthorizationCode | None:
    """The live code ``value`` handed to ``client_id``, or None."""
    held = await get_cache().get(_CODE + value)
    if held is None or held["client_id"] != client_id:
        return None
    return AuthorizationCode.model_validate(held)


async def spend(value: str) -> bool:
    """Take code ``value`` for a token, False if it was already taken: one
    step, so two trades of one code at once mint one token."""
    return await get_cache().claim(_SPENT + value, CODE_TTL)
