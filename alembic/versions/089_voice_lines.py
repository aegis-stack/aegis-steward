"""voice_line: what the app tells a voice model, out of code

A live call's cues (its greeting, the check-in, the goodbye, a picture
shown, the wrap-up), how a speech model reads a line, and how the
pronunciation list is put were constants in code. Each is now a row by
name, seeded once.

Revision ID: 089
Revises: 088
Create Date: 2026-12-08 00:00:00.000000

Proven by the table (``voice_line``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision: str = "089"
down_revision: str | None = "088"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("table", "voice_line")


def upgrade() -> None:
    # The seeds' one home is the code that seeds a new table.
    from app.services.ai.models.voice.line import seed

    op.create_table(
        "voice_line",
        sa.Column("key", sqlmodel.sql.sqltypes.AutoString(length=32), nullable=False),
        sa.Column("text", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    seed(op.get_bind())


def downgrade() -> None:
    op.drop_table("voice_line")
