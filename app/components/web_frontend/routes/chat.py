"""Steward's own mount of the chat surface (``chat_surface.ChatSurface``):
the Chat section's page and the Illiana drawer on every app page, answering
as Illiana for the household. Every route but the page is the surface's
(``routes/partials/chat_surface.py``), the call's socket too
(``chat_live.live_router``); the request gate already guards them.
"""

from fastapi import Request
from fastapi.responses import HTMLResponse, Response

from app.components.web_frontend import chat_surface
from app.components.web_frontend.chat_surface import ChatSurface
from app.components.web_frontend.nav import section
from app.components.web_frontend.rendering import render, templates
from app.components.web_frontend.routes.partials.chat_live import live_router
from app.components.web_frontend.routes.partials.chat_surface import chat_router
from app.services.ai.service import keep_warm
from app.services.finance.service import FINANCE_VOICE_AGENT_SLUG, STANDALONE_USER_ID

SECTION = section("chat")
# The history her conversations already list under (surface "finance").
STEWARD = ChatSurface(
    path=SECTION.path,
    user=STANDALONE_USER_ID,
    surface="finance",
    agent_slug="finance-assistant",
    voice_agent_slug=FINANCE_VOICE_AGENT_SLUG,
)

# The chat a local model reads ahead for, at startup and on a model switch.
keep_warm(STEWARD.agent_slug, STEWARD.user)


async def _signed_in() -> None:
    """The request gate (``middleware/request_gate.py``) has already let
    the request in; the surface needs no second guard."""


router = chat_router(STEWARD, _signed_in)
# The page's live call (``chat_live``): a socket, included beside ``router``.
sockets = live_router(STEWARD, _signed_in)
# For the shell's drawer, whose header is on every page (``app_chat_path``).
templates.env.globals["app_chat_approvals"] = chat_surface.approvals_url(STEWARD)


@router.get("", response_class=HTMLResponse, include_in_schema=False)
async def chat_page(request: Request) -> Response:
    """The Chat section: the page is the surface."""
    context = await chat_surface.surface_context(STEWARD)
    return render(request, "pages/chat.html", {"section": SECTION, **context})
