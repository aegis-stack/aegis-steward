"""voice_clip: a clone's clip is a row you can see, name and reuse

A clone's clip lived only inside its voice id
(``mlx_audio:cloned:<source>@<key>``) and could not be named, played,
reused or deleted. Each clip is now a row (its name, its audio's storage
key, the words said in it, its source), and a clone is spoken from one
(``mlx_audio:clip:<id>``). Every profile on a saved clone moves to a clip
of the same audio, one clip per stored audio.

Revision ID: 092
Revises: 091
Create Date: 2026-12-11 00:00:00.000000

Proven by the table (``voice_clip``).
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision: str = "092"
down_revision: str | None = "091"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("table", "voice_clip")

# A saved clone's voice, and a clip's, as of this revision.
CLONED, CLIP = "mlx_audio:cloned:", "mlx_audio:clip:"
# What every clip so far says (``cloning.PASSAGE`` as of this revision).
PASSAGE = (
    "Good morning. I've had a look through everything that came in "
    "overnight, and honestly, it's a fairly quiet day. Nothing that needs "
    "you before lunch."
)


def _name(source: str) -> str:
    """A clip's name from its source voice's id: its name on its server."""
    return source.split(":", 1)[-1]


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        "voice_clip",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", text(length=100), nullable=False),
        sa.Column("key", text(length=200), nullable=False),
        sa.Column("words", text(length=2000), nullable=False),
        sa.Column("source", text(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    bind = op.get_bind()
    rows: list[Any] = bind.execute(
        sa.text("SELECT id, voice FROM voice_profile WHERE voice LIKE :cloned"),
        {"cloned": f"{CLONED}%@%"},
    ).all()
    made: dict[str, int] = {}
    for row in rows:
        source, _, key = row.voice.removeprefix(CLONED).partition("@")
        if key not in made:
            bind.execute(
                sa.text(
                    "INSERT INTO voice_clip (name, key, words, source, created_at) "
                    "VALUES (:name, :key, :words, :source, CURRENT_TIMESTAMP)"
                ),
                {"name": _name(source), "key": key, "words": PASSAGE, "source": source},
            )
            made[key] = bind.execute(
                sa.text("SELECT id FROM voice_clip WHERE key = :key"), {"key": key}
            ).scalar_one()
        bind.execute(
            sa.text("UPDATE voice_profile SET voice = :voice WHERE id = :id"),
            {"voice": f"{CLIP}{made[key]}", "id": row.id},
        )


def downgrade() -> None:
    """Each profile on a clip goes back to a saved clone of its audio."""
    bind = op.get_bind()
    clips: list[Any] = bind.execute(
        sa.text("SELECT id, key, source FROM voice_clip")
    ).all()
    for clip in clips:
        bind.execute(
            sa.text("UPDATE voice_profile SET voice = :voice WHERE voice = :clip"),
            {"voice": f"{CLONED}{clip.source}@{clip.key}", "clip": f"{CLIP}{clip.id}"},
        )
    op.drop_table("voice_clip")
