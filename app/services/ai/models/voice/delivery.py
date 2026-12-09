"""What each delivery choice tells the speech model, as rows
(``domains/voice/delivery``): a table per dial, its choices by key, and
the styles, each setting three of the dials. A voice profile picks one of
each by key. A new table starts with the seeds there; after that the rows
are edited, never refreshed."""

from functools import partial
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, Table, event
from sqlmodel import Field, SQLModel

from app.core.seed import seeded_on_create

CHOICE_KEY = 16


class _Choice(SQLModel):
    """One choice of a dial: its key, and what it tells the model (none:
    left to the model)."""

    key: str = Field(primary_key=True, max_length=CHOICE_KEY)
    text: str | None = None
    sort_order: int = 0


class VoicePace(_Choice, table=True):
    """How fast she speaks, each choice as told to the speech model."""

    __tablename__ = "voice_pace"


class VoiceEnergy(_Choice, table=True):
    """How much energy she speaks with, each choice as told to the model."""

    __tablename__ = "voice_energy"


class VoiceEmotion(_Choice, table=True):
    """The feeling she speaks with, each choice as told to the model."""

    __tablename__ = "voice_emotion"


class VoiceAccent(_Choice, table=True):
    """The accent she speaks in, where the model steers one."""

    __tablename__ = "voice_accent"

    locale: str | None = Field(default=None, max_length=CHOICE_KEY)  # BCP-47


class VoiceWrites(_Choice, table=True):
    """How she words things, told to the model that writes her words."""

    __tablename__ = "voice_writes"


class VoiceStyle(SQLModel, table=True):
    """A premade starting point: how it sounds, and where it sets the dials."""

    __tablename__ = "voice_style"

    key: str = Field(primary_key=True, max_length=CHOICE_KEY)
    label: str
    affect: str
    tone: str
    pace: str = Field(foreign_key="voice_pace.key", max_length=CHOICE_KEY)
    energy: str = Field(foreign_key="voice_energy.key", max_length=CHOICE_KEY)
    emotion: str = Field(foreign_key="voice_emotion.key", max_length=CHOICE_KEY)
    sort_order: int = 0


# Each dial's table, by dial (``delivery.DIAL_NAMES``).
DIAL_TABLES = {
    "pace": VoicePace,
    "energy": VoiceEnergy,
    "emotion": VoiceEmotion,
    "accent": VoiceAccent,
    "writes": VoiceWrites,
}


def _dial_seeds(dial: str) -> list[dict[str, Any]]:
    from app.services.ai.domains.voice.delivery import SEEDED_DIALS

    return [
        {"key": key, "text": text, "sort_order": order}
        for order, (key, text) in enumerate(SEEDED_DIALS[dial].items())
    ]


def _style_seeds() -> list[dict[str, Any]]:
    from app.services.ai.domains.voice.delivery import SEEDED_STYLES

    named = ("label", "affect", "tone", "pace", "energy", "emotion")
    return [
        {
            "key": key,
            **{name: getattr(style, name) for name in named},
            "sort_order": order,
        }
        for order, (key, style) in enumerate(SEEDED_STYLES.items())
    ]


# A new dial table, and the style table, start with their seeds
# (``delivery.SEEDED_DIALS``, ``SEEDED_STYLES``; revision 086).
_DIAL_SEEDS = {
    dial: seeded_on_create(table.__table__, partial(_dial_seeds, dial))
    for dial, table in DIAL_TABLES.items()
}
seed_styles = seeded_on_create(VoiceStyle.__table__, _style_seeds)


def seed_dial(connection: Connection, dial: str) -> None:
    """A dial table's seeds (revision 086)."""
    _DIAL_SEEDS[dial](connection)


def seed_locales(connection: Connection) -> None:
    """The accents' locales (``delivery.SEEDED_LOCALES``), set on the rows
    the seeds made. Runs when the column or a new table is made, never
    again."""
    from app.services.ai.domains.voice.delivery import SEEDED_LOCALES

    accents = sa.table("voice_accent", sa.column("key"), sa.column("locale"))
    connection.execute(
        accents.update().where(accents.c.key == sa.bindparam("held")),
        [{"held": key, "locale": code} for key, code in SEEDED_LOCALES.items()],
    )


@event.listens_for(VoiceAccent.__table__, "after_create")
def _seed_locales(table: Table, connection: Connection, **_kw: Any) -> None:
    seed_locales(connection)  # after its seeds: listeners run in order
