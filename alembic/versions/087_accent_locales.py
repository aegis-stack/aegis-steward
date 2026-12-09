"""accent locales: the locale each accent is spoken in, on its row

Gemini Live conditions a prebuilt voice on en-US unless the session names
a locale, over an accent its instructions ask for. Each accent's locale
(BCP-47) is a column of its row, set for the seeded accents.

Revision ID: 087
Revises: 086
Create Date: 2026-12-08 00:00:00.000000

Proven by the column (``voice_accent.locale``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision: str = "087"
down_revision: str | None = "086"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("column", "voice_accent", "locale")


def upgrade() -> None:
    # The seeds' one home is the code that seeds a new table.
    from app.services.ai.models.voice.delivery import seed_locales

    op.add_column(
        "voice_accent",
        sa.Column("locale", sqlmodel.sql.sqltypes.AutoString(length=16), nullable=True),
    )
    seed_locales(op.get_bind())


def downgrade() -> None:
    with op.batch_alter_table("voice_accent") as batch_op:
        batch_op.drop_column("locale")
