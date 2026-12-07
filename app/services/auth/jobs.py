"""Background cleanup for auth tables.

Keeps the ``refresh_token`` row count bounded by deleting rows whose
``expires_at`` is older than ``REFRESH_TOKEN_RETENTION_DAYS`` (defined
in :mod:`app.services.auth.domains.sessions.tokens`). Revoked rows stay
visible for that grace window so audit / forensic queries
("who-signed-out-when") still work.
"""

from datetime import datetime, timedelta

from sqlmodel import delete

from app.core.db import get_async_session
from app.core.log import logger
from app.core.time import utcnow
from app.models.refresh_token import RefreshToken
from app.services.auth.service import REFRESH_TOKEN_RETENTION_DAYS


def _cutoff() -> datetime:
    return utcnow() - timedelta(days=REFRESH_TOKEN_RETENTION_DAYS)


async def cleanup_expired_refresh_tokens_job() -> None:
    """Daily scheduler job: delete refresh-token rows whose
    ``expires_at`` is older than the retention window.

    On an async session: a blocking one waits for the write lock with
    the worker's loop stopped, and a session on that loop holding the
    lock (the next job's read of the picked model, begun beside this at
    midnight) then cannot commit and let go; every process was locked
    out for the whole busy timeout (2026-12-07).
    An index on ``expires_at`` would be a future optimisation; the table
    is small enough that a full scan is fine.
    """
    cutoff = _cutoff()
    async with get_async_session() as session:
        stmt = delete(RefreshToken).where(RefreshToken.expires_at < cutoff)
        result = await session.exec(stmt)
    deleted = result.rowcount
    logger.info(
        "Refresh token cleanup completed",
        extra={"deleted": deleted, "cutoff": cutoff.isoformat()},
    )
