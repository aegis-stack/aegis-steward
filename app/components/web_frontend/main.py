"""Web frontend component - Jinja2 + htmx + Alpine.js.

Pages are served at ``/`` by the same webserver that hosts the API and the
Flet dashboard at ``/dashboard``. The pieces live beside this module:
``assets.py`` (fingerprinted URLs, cache policy), ``filters.py`` (Jinja
filters), ``rendering.py`` (the environment, ``render``, ``with_toast``),
``nav.py`` (the section list). Route modules import from those: full-page
handlers live in ``routes/pages.py``, fragment handlers in
``routes/partials/``, each Steward section in its own ``routes/`` module.
"""

import importlib.util

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute, iter_route_contexts

CHANGES = "app.components.web_frontend.routes.partials.changes"
# The queue as a list, and its cards that decide many rows at once.
CHANGES_QUEUE = f"{CHANGES}_queue"
OVERSEER_CHAT = "app.components.web_frontend.routes.partials.overseer_ai_chat"
SITE = "app.components.web_frontend.routes.site"
MEETINGS = "app.components.web_frontend.routes.meetings"
MCP_CONNECT = "app.components.web_frontend.routes.mcp_connect"


def create_web_frontend_app() -> APIRouter:
    """Create the web frontend router with page and partial routes.

    None of them belong in the API's OpenAPI schema. Each is tagged
    ``overseer`` or ``web``, so route lists group them apart from the API.
    The root is ``pages.py``'s redirect to Overview: Steward has no
    landing page, so the framework's ``routes/landing.py`` is not mounted.
    """
    router = APIRouter()

    from app.components.web_frontend.routes.chat import router as chat_router
    from app.components.web_frontend.routes.chat import sockets as chat_sockets
    from app.components.web_frontend.routes.contact_faces import (
        router as contact_faces_router,
    )
    from app.components.web_frontend.routes.contacts import router as contacts_router
    from app.components.web_frontend.routes.documents import router as documents_router
    from app.components.web_frontend.routes.facts import (
        accounts as account_facts_router,
    )
    from app.components.web_frontend.routes.facts import router as facts_router
    from app.components.web_frontend.routes.finance import router as finance_router
    from app.components.web_frontend.routes.finance.positions import (
        router as positions_router,
    )
    from app.components.web_frontend.routes.icons import router as icons_router
    from app.components.web_frontend.routes.jobs import router as jobs_router
    from app.components.web_frontend.routes.mail import router as mail_router
    from app.components.web_frontend.routes.matter_faces import (
        router as faces_router,
    )
    from app.components.web_frontend.routes.matter_papers import (
        router as papers_router,
    )
    from app.components.web_frontend.routes.matter_timeline import (
        router as timeline_router,
    )
    from app.components.web_frontend.routes.matters import router as matters_router
    from app.components.web_frontend.routes.pages import router as pages_router
    from app.components.web_frontend.routes.policies import router as policies_router
    from app.components.web_frontend.routes.request_items import (
        router as items_router,
    )
    from app.components.web_frontend.routes.requests import router as requests_router
    from app.components.web_frontend.routes.signins import router as signins_router

    router.include_router(pages_router, include_in_schema=False)
    router.include_router(finance_router)
    router.include_router(jobs_router)
    router.include_router(matters_router)
    router.include_router(faces_router)
    router.include_router(papers_router)
    router.include_router(timeline_router)
    router.include_router(requests_router)
    router.include_router(items_router)
    router.include_router(facts_router)
    router.include_router(account_facts_router)
    router.include_router(signins_router)
    router.include_router(policies_router)
    router.include_router(positions_router)
    router.include_router(contacts_router)
    router.include_router(contact_faces_router)
    router.include_router(documents_router)
    router.include_router(mail_router)
    router.include_router(icons_router)
    router.include_router(chat_router, include_in_schema=False)
    router.include_router(chat_sockets)
    # The change queue's approval cards (the signed-in user's, not the
    # Overseer's alone), on the stacks that ship the queue.
    if importlib.util.find_spec(CHANGES) is not None:
        changes = importlib.import_module(CHANGES)
        router.include_router(changes.router, include_in_schema=False)
        queue = importlib.import_module(CHANGES_QUEUE)
        router.include_router(queue.router, include_in_schema=False)
        # The cards wear their subject's face and open the page they cite
        # in the document reader, drawn only where the document has one.
        from app.components.web_frontend.routes.documents import reading_url
        from app.components.web_frontend.routes.finance.change_marks import (
            change_marks,
        )
        from app.services.documents.service import pictured

        changes.face_provider(change_marks)
        changes.document_reader = reading_url
        changes.pictured = pictured
    # The Meetings page (an app page, each meeting its owner's), on the
    # stacks with the meetings service.
    if importlib.util.find_spec(MEETINGS) is not None:
        meetings = importlib.import_module(MEETINGS)
        router.include_router(meetings.router, include_in_schema=False)
    # Signing an agent in over MCP, and the apps a person let in, on the
    # stacks where someone can sign in to one.
    if importlib.util.find_spec(MCP_CONNECT) is not None:
        connect = importlib.import_module(MCP_CONNECT)
        router.include_router(connect.router, include_in_schema=False)
    # The Overseer chat's live call: a socket, outside the pages' gate,
    # behind its own (routes/partials/overseer_ai_chat.py).
    if importlib.util.find_spec(OVERSEER_CHAT) is not None:
        sockets = importlib.import_module(OVERSEER_CHAT).sockets
        if sockets is not None:
            router.include_router(sockets)
    # The project's own public site, when it has one (routes/site.py):
    # last, so no route of its can stand in front of the framework's.
    if importlib.util.find_spec(SITE) is not None:
        site = importlib.import_module(SITE)
        router.include_router(site.router, include_in_schema=False)
    for route in iter_route_contexts(router.routes):
        if isinstance(own := route.original_route, APIRoute):
            own.tags = ["overseer" if "/overseer" in route.path else "web"]

    return router


def add_error_pages(app: FastAPI) -> None:
    """The pages an exception renders instead of JSON: Overseer's "admins
    only" refusal, where the stack has auth (``overseer_access``)."""
    from app.components.web_frontend.overseer_access import add_refusal_page

    add_refusal_page(app)
