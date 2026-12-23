"""FastAPI dependency providers for the matters service.

Mirrors ``documents/deps.py``. Owner scoping is ``get_owner_user_id`` in
``app.services.shared.deps``.
"""

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_db
from app.services.matters.service import MatterService


async def get_matter_service(
    db: AsyncSession = Depends(get_async_db),
) -> MatterService:
    """Provide a MatterService on the request's one session, committed
    when its handler returns."""
    return MatterService(db)
