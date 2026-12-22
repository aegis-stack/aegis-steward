"""``mcp-tokens``: make, list and revoke a person's MCP tokens
(``app.components.mcp.tokens``)."""

from typing import Annotated

import typer

from app.cli import theme
from app.components.mcp import tokens
from app.components.mcp.models.tokens import DEFAULT_SCOPE
from app.core.db import get_async_session
from app.core.formatting import format_relative_time
from app.services.auth.service import UserService

app = typer.Typer(help="A person's MCP tokens, for clients beyond stdio.")
console = theme.console()

Email = Annotated[str, typer.Option("--email", help="Whose tokens.")]


async def _holder(email: str) -> int:
    """The id of the person ``email`` names; exits 1 for nobody."""
    async with get_async_session() as db:
        user = await UserService(db).get_user_by_email(email)
    if user is None or user.id is None:
        console.print(f"No user {email}.", style=theme.ERROR)
        raise typer.Exit(1)
    return user.id


@app.command()
async def create(
    email: Email,
    name: Annotated[str, typer.Option("--name", help="What the token is for.")],
    scope: Annotated[
        str, typer.Option("--scope", help="read, or propose (read and propose).")
    ] = DEFAULT_SCOPE,
) -> None:
    """Make a token. Its value is printed this once."""
    holder = await _holder(email)
    async with get_async_session() as db:
        try:
            row, value = await tokens.create(db, holder, name, scope)
        except ValueError as exc:
            console.print(str(exc), style=theme.ERROR)
            raise typer.Exit(1) from None
    console.print(f"Token {row.id} ({row.scope}). Shown once:")
    console.print(value, soft_wrap=True)


@app.command("list")
async def list_tokens(email: Email) -> None:
    """The live tokens, newest first; never their values."""
    holder = await _holder(email)
    async with get_async_session() as db:
        rows = await tokens.live(db, holder)
    if not rows:
        console.print("No tokens.")
        return
    for row in rows:
        used = format_relative_time(row.last_used_at) if row.last_used_at else "never"
        console.print(f"{row.id}  {row.name}  {row.scope}  {row.hint}...  used {used}")


@app.command()
async def revoke(
    email: Email,
    token_id: Annotated[int, typer.Argument(help="The token's id (from list).")],
) -> None:
    """Revoke a token: it fails on its next use."""
    holder = await _holder(email)
    async with get_async_session() as db:
        revoked = await tokens.revoke(db, token_id, holder)
    if not revoked:
        console.print(f"No live token {token_id}.", style=theme.ERROR)
        raise typer.Exit(1)
    console.print(f"Token {token_id} revoked.")
