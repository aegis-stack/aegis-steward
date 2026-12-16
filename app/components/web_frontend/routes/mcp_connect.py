"""What a person sees of MCP: the Allow page a client's sign-in sends them
to (``mcp.oauth``), which app asks, what it may reach, Allow or Deny; and
Settings > Apps, the apps they let in, each to disconnect. Behind the gate
like every page, so someone signed out signs in first and comes back here.
Overseer > MCP is the operator's view; this is the person's, from the same
rows (``ui_mcp.token_row``) and the same revoke (``tokens.revoke``).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.middleware.security_headers import policy
from app.components.mcp import oauth, tokens
from app.components.mcp.http import CONNECT
from app.components.web_frontend.confirming import confirm_dialog
from app.components.web_frontend.nav import section, settings_nav
from app.components.web_frontend.rendering import (
    columns,
    dialog_done,
    or_404,
    render,
    templates,
)
from app.core.db import get_async_db
from app.services.shared.deps import get_token_holder
from app.services.system.ui_mcp import (
    SCOPE_ABOUT,
    SCOPE_LABELS,
    TOKEN_COLUMNS,
    token_row,
)

router = APIRouter()

APPS = section("settings").path + "/apps"
# Overseer's token columns, less the value's hint: an app is known by name.
APP_COLUMNS = tuple(c for c in TOKEN_COLUMNS if c[0] != "hint")


@router.get(f"{CONNECT}/{{ask_id}}", response_class=HTMLResponse)
async def connect_page(request: Request, ask_id: str) -> HTMLResponse:
    held = or_404(await oauth.asked(ask_id))
    return templates.TemplateResponse(
        request=request,
        name="pages/auth/connect.html",
        context={
            "client_name": held.client_name,
            "back": held.back,
            "local": held.local,
            "apps": APPS,
            "scopes": [
                (scope, SCOPE_LABELS[scope], SCOPE_ABOUT[scope])
                for scope in held.scopes
            ],
        },
        # Allow sends the browser back to the client: the form may go there.
        headers={"Content-Security-Policy": policy(held.origin)},
    )


@router.post(f"{CONNECT}/{{ask_id}}")
async def connect_answer(
    ask_id: str,
    holder: int | None = Depends(get_token_holder),
    scope: Annotated[str | None, Form()] = None,
) -> RedirectResponse:
    """Back to the client: allowed for ``scope``, its token ``holder``'s,
    or denied (no scope)."""
    held = or_404(await oauth.asked(ask_id))
    if scope is not None and scope not in held.scopes:
        raise HTTPException(status_code=400, detail="Not a scope this app asked for")
    assert holder is not None  # signed in: the gate let nobody else here
    return RedirectResponse(await oauth.answer(held, holder, scope), status_code=303)


@router.get(APPS, include_in_schema=False)
async def apps(
    request: Request,
    holder: int | None = Depends(get_token_holder),
    db: AsyncSession = Depends(get_async_db),
) -> Response:
    """The apps the signed-in person let in, newest first."""
    rows = await tokens.live(db, holder)
    return render(
        request,
        "pages/settings/apps.html",
        {
            "section": section("settings"),
            **settings_nav("apps"),
            "apps": [token_row(row.model_dump()) for row in rows],
            "app_columns": columns(APP_COLUMNS),
            "path": APPS,
        },
    )


@router.get(APPS + "/{token_id:int}/disconnect", include_in_schema=False)
async def confirm_disconnect(
    request: Request,
    token_id: int,
    holder: int | None = Depends(get_token_holder),
    db: AsyncSession = Depends(get_async_db),
) -> Response:
    row = or_404(await tokens.held(db, token_id, holder))
    return confirm_dialog(
        request,
        title=f"Disconnect {row.name}?",
        body="It is refused from its next request. Connect it again any time.",
        url=f"{APPS}/{row.id}",
        label="Disconnect",
    )


@router.delete(APPS + "/{token_id:int}", include_in_schema=False)
async def disconnect(
    token_id: int,
    holder: int | None = Depends(get_token_holder),
    db: AsyncSession = Depends(get_async_db),
) -> Response:
    if not await tokens.revoke(db, token_id, holder):
        raise HTTPException(status_code=404)
    await db.commit()
    return dialog_done(APPS, "Disconnected.")
