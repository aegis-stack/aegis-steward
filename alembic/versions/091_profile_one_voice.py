"""voice_profile one voice: her on another engine is another profile

A profile held a voice per engine, and which one was heard depended on
the engine in use, so a profile named one voice and spoke another. Each
profile keeps the voice on its own engine (090's ``tts_provider``); every
other engine it had a voice on becomes a profile of its own, named after
the engine ("Illiana (OpenAI)"), with the same delivery and speed, on that
engine's default model for the voice. A profile with no voice of its own
gets its engine's default, the one it spoke: the column is required.

Revision ID: 091
Revises: 090
Create Date: 2026-12-10 00:00:00.000000

Proven by the column (``voice_profile.voice``).
"""

from collections.abc import Sequence
import json
from typing import Any

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision: str = "091"
down_revision: str | None = "090"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("column", "voice_profile", "voice")

# Each engine as a split profile's name says it, as of this revision.
ENGINES = {
    "openai": "OpenAI",
    "gemini": "Gemini",
    "local_server": "Kokoro",
    "mlx_audio": "mlx-audio",
}
# Each engine's default voice, as of this revision: what a profile with
# none of its own on its engine spoke.
DEFAULTS = {
    "openai": "alloy",
    "gemini": "Kore",
    "local_server": "local_server:af_heart",
    "mlx_audio": "mlx_audio:serena",
}
# Not copied to a split profile: its own, or what it is given.
OWN = {"id", "name", "is_active", "voices", "voice", "tts_provider", "tts_model"}


def _voices(row: Any) -> dict[str, str]:
    voices = json.loads(row.voices) if isinstance(row.voices, str) else row.voices
    return voices or {}


def _free(name: str, taken: set[str]) -> str:
    """``name``, or it numbered where a profile already has it."""
    found, n = name, 2
    while found in taken:
        found, n = f"{name} {n}", n + 1
    taken.add(found)
    return found


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString()
    with op.batch_alter_table("voice_profile", schema=None) as batch_op:
        batch_op.add_column(sa.Column("voice", text, nullable=True))

    bind = op.get_bind()
    rows: list[Any] = bind.execute(sa.text("SELECT * FROM voice_profile")).all()
    taken = {row.name for row in rows}
    for row in rows:
        voices = _voices(row)
        bind.execute(
            sa.text("UPDATE voice_profile SET voice = :voice WHERE id = :id"),
            {
                "voice": voices.get(row.tts_provider)
                or DEFAULTS.get(row.tts_provider, ""),
                "id": row.id,
            },
        )
        kept = {k: v for k, v in row._mapping.items() if k not in OWN}
        for provider, voice in voices.items():
            if provider == row.tts_provider:
                continue
            split = kept | {
                "name": _free(f"{row.name} ({ENGINES.get(provider, provider)})", taken),
                "is_active": False,
                "voices": "{}",
                "voice": voice,
                "tts_provider": provider,
                "tts_model": None,
            }
            columns = ", ".join(split)
            values = ", ".join(f":{k}" for k in split)
            bind.execute(
                sa.text(f"INSERT INTO voice_profile ({columns}) VALUES ({values})"),
                split,
            )

    with op.batch_alter_table("voice_profile", schema=None) as batch_op:
        batch_op.alter_column("voice", existing_type=text, nullable=False)
        batch_op.drop_column("voices")


def downgrade() -> None:
    """Each profile's one voice becomes its voice on its engine; the split
    profiles stay as they are."""
    with op.batch_alter_table("voice_profile", schema=None) as batch_op:
        batch_op.add_column(sa.Column("voices", sa.JSON(), nullable=True))
    bind = op.get_bind()
    rows: list[Any] = bind.execute(
        sa.text("SELECT id, tts_provider, voice FROM voice_profile")
    ).all()
    for row in rows:
        voices = {row.tts_provider: row.voice}
        bind.execute(
            sa.text("UPDATE voice_profile SET voices = :voices WHERE id = :id"),
            {"voices": json.dumps(voices), "id": row.id},
        )
    with op.batch_alter_table("voice_profile", schema=None) as batch_op:
        batch_op.drop_column("voice")
