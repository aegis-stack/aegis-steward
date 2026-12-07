"""What the LLM catalog needs on boot, in one place.

Two questions, each asked only when the answer could be "nothing yet":
is the remote catalog populated, and - on an install with the inference
component - are the locally pulled tags registered. Both are guarded so a
dev hot-reload never re-runs a sync against a catalog that is already
current, and both treat an unreachable source as a warning, not a
failed boot.
"""

from sqlmodel import Session

from app.components.inference import inference_engine_class
from app.core.db import engine
from app.core.log import logger
from app.services.ai.service import (
    local_models_present,
    sync_llm_catalog,
)


async def seed_llm_catalog() -> None:
    """Sync whatever the picker would otherwise be missing."""
    from app.core.config import settings
    from app.services.ai.service import active_model

    # The picked model's engine, not .env's: hooks run in no set order, and
    # the one that applies the pick may not have yet (as ``chat_warm``).
    await active_model.sync_from_db(settings)
    running = inference_engine_class()
    with Session(engine) as session:
        if not running.SERVES:
            # No chat model server: no local tags to register, only a
            # former engine's to turn off.
            if local_models_present(session):
                await sync_llm_catalog(session, mode="chat", source="local")
            return
        # A fresh local stack's picker is empty without this (why:
        # ``local_models_present``), and so is a switched engine's. Every
        # engine that answers is synced; the picked model's decides whether.
        if local_models_present(session, engine=running.NAME):
            logger.info("Local models already in the catalog")
            return
        result = await sync_llm_catalog(session, mode="chat", source="local")
        logger.info(f"Local models registered: {result.models_added} models")
