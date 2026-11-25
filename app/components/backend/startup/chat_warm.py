"""Read the chat's opening into a local model at startup (``chat.warm``),
on the worker: the first question then meets a warm cache, not minutes of
reading. Nothing on a hosted model."""

from typing import Any


async def startup_hook() -> Any:
    from app.core.config import settings
    from app.services.ai.service import active_model, enqueue_warm

    # The model picked, not .env's: hooks run in no set order, and the
    # one that applies the pick (``saved_overrides``) may not have yet.
    await active_model.sync_from_db(settings)
    await enqueue_warm()
