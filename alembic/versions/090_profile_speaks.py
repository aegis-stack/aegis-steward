"""voice_profile speaks: the engine and model that say her are the voice's

The call setup chose the speech engine and model for every voice, and the
voice held one voice per engine, so a profile with none on the engine in
use was spoken by that engine's default (2026-12-08: Illiana on mlx-audio
was Serena). The speech engine and model move to each profile: picking a
voice picks what says it. Each profile keeps the setup's where it has a
voice there; else it speaks on its first engine, on that engine's default
model.

Revision ID: 090
Revises: 089
Create Date: 2026-12-09 00:00:00.000000

Proven by the column (``voice_profile.tts_provider``).
"""

from collections.abc import Sequence
import json
from typing import Any

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision: str = "090"
down_revision: str | None = "089"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("column", "voice_profile", "tts_provider")

# The engine a profile speaks on when nothing else names one.
FALLBACK = "openai"


def _voices(row: Any) -> dict[str, str]:
    voices = json.loads(row.voices) if isinstance(row.voices, str) else row.voices
    return voices or {}


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString()
    with op.batch_alter_table("voice_profile", schema=None) as batch_op:
        batch_op.add_column(sa.Column("tts_provider", text, nullable=True))
        batch_op.add_column(sa.Column("tts_model", text, nullable=True))

    bind = op.get_bind()
    setup = bind.execute(
        sa.text("SELECT tts_provider, tts_model FROM call_setup LIMIT 1")
    ).first()
    rows: list[Any] = bind.execute(
        sa.text("SELECT id, voices FROM voice_profile")
    ).all()
    for row in rows:
        voices = _voices(row)
        if setup is not None and setup.tts_provider in voices:
            provider, model = setup.tts_provider, setup.tts_model
        else:
            fallback = setup.tts_provider if setup is not None else FALLBACK
            provider, model = next(iter(voices), fallback), None
        bind.execute(
            sa.text(
                "UPDATE voice_profile SET tts_provider = :provider,"
                " tts_model = :model WHERE id = :id"
            ),
            {"provider": provider, "model": model, "id": row.id},
        )

    with op.batch_alter_table("voice_profile", schema=None) as batch_op:
        batch_op.alter_column("tts_provider", existing_type=text, nullable=False)
    with op.batch_alter_table("call_setup", schema=None) as batch_op:
        batch_op.drop_column("tts_provider")
        batch_op.drop_column("tts_model")


def downgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString()
    with op.batch_alter_table("call_setup", schema=None) as batch_op:
        batch_op.add_column(sa.Column("tts_provider", text, nullable=True))
        batch_op.add_column(sa.Column("tts_model", text, nullable=True))

    bind = op.get_bind()
    # The active profile's engine and model (else the first's).
    spoken = bind.execute(
        sa.text(
            "SELECT tts_provider, tts_model FROM voice_profile"
            " ORDER BY is_active DESC, id LIMIT 1"
        )
    ).first()
    bind.execute(
        sa.text("UPDATE call_setup SET tts_provider = :provider, tts_model = :model"),
        {
            "provider": spoken.tts_provider if spoken else FALLBACK,
            "model": spoken.tts_model if spoken else None,
        },
    )

    with op.batch_alter_table("call_setup", schema=None) as batch_op:
        batch_op.alter_column("tts_provider", existing_type=text, nullable=False)
    with op.batch_alter_table("voice_profile", schema=None) as batch_op:
        batch_op.drop_column("tts_provider")
        batch_op.drop_column("tts_model")
