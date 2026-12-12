"""Asking before an action nothing brings back, in the one modal, and
the answer once it is done. Never the browser's ``hx-confirm``: its box
is unstyled and its button says OK."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from .rendering import close_dialog, dialog, templates, with_toast


def confirm_dialog(
    request: Request,
    *,
    title: str,
    body: str,
    url: str,
    label: str = "Remove",
    method: str = "delete",
) -> Response:
    """``title`` the question, ``body`` what it costs, and a ``label``
    button sending ``method`` to ``url``. It swaps nothing; the action's
    own response closes the dialog (``gone``, ``dialog_done``)."""
    return dialog(
        request,
        "partials/confirm.html",
        title=title,
        body=body,
        url=url,
        label=label,
        method=method,
    )


def gone(request: Request, element_id: str, toast: str) -> Response:
    """A confirmed removal's answer: ``element_id`` leaves the page out of
    band, the dialog closes, and the toast says what went."""
    response = templates.TemplateResponse(
        request=request,
        name="partials/removed.html",
        context={"removed": element_id},
    )
    return close_dialog(with_toast(response, toast))
