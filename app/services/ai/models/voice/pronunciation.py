"""How a term is said: the one list every voice says, as rows
(``domains/voice/spoken``). A new table starts with the stack's own names
(``spoken.SEEDED``); after that the rows are edited, never refreshed."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, Table, event
from sqlmodel import Field, SQLModel

from app.core.time import utcnow

TERM_LENGTH = 100


class VoicePronunciation(SQLModel, table=True):
    """One term and how every voice says it, one row per ``key``
    (``spoken.term_key``)."""

    __tablename__ = "voice_pronunciation"

    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(unique=True, index=True, max_length=TERM_LENGTH)
    term: str = Field(max_length=TERM_LENGTH)
    say: str = Field(max_length=200)
    updated_at: datetime = Field(default_factory=utcnow)


# The columns a seed fills, fixed: a migration seeding through the model
# would write a column a later revision adds, before that revision runs.
SEEDING = sa.table(
    "voice_pronunciation",
    sa.column("key"),
    sa.column("term"),
    sa.column("say"),
    sa.column("updated_at"),
)


def seed(connection: Connection) -> None:
    """Put in each seed (``spoken.SEEDED``) whose term has no row yet; a
    row already there, an edit, is kept. Runs when the table is made and
    once in revision 085, never at boot: a term removed would come back."""
    from app.services.ai.domains.voice.spoken import SEEDED

    held = set(connection.execute(sa.select(SEEDING.c.key)).scalars())
    now = utcnow()
    missing = [
        {"key": said.key, "term": said.term, "say": said.say, "updated_at": now}
        for said in SEEDED
        if said.key not in held
    ]
    if missing:
        connection.execute(SEEDING.insert(), missing)


@event.listens_for(VoicePronunciation.__table__, "after_create")
def _seed(table: Table, connection: Connection, **_kw: Any) -> None:
    seed(connection)
