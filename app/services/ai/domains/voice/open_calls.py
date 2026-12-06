"""Each open call's session, by its conversation, so what happens beside
a call reaches it (``tell_call``); the page's call keeps it
(``chat_live``).

An approval made on a call was told to the conversation as a typed turn
on the worker: a second model run beside the call on the same local
model, which pushed the call's prompt out of its cache. Her next answer
on the call waited 101 s (2026-12-06).
"""

from typing import Any

# ponytail: per process; a webserver on several workers tells only the
# calls on its own. Move to a Redis channel if the webserver scales out.
_OPEN: dict[str, Any] = {}


def hold(conversation_id: str, session: Any) -> None:
    """``session`` is the call on ``conversation_id`` until ``release``."""
    _OPEN[conversation_id] = session


def release(conversation_id: str, session: Any) -> None:
    """``session`` no longer the call on ``conversation_id``; a call that
    has since replaced it stays."""
    if _OPEN.get(conversation_id) is session:
        del _OPEN[conversation_id]


def tell_call(conversation_id: str, text: str) -> bool:
    """``text`` queued for the call open on ``conversation_id``, answered
    there at its next turn; False with no call to take it. Queued, never
    sent at once: sending waits on the call's audio and would cut into an
    answer under way. An answer written is not yet an answer said: only
    the cascade holds the words until it is (``CascadeConnection._answer``);
    a realtime engine answers them under its own voice."""
    session = _OPEN.get(conversation_id)
    if session is None:
        return False
    try:
        session.enqueue(text)
    except Exception:  # noqa: BLE001 - a call hanging up as it is told
        return False
    return True
