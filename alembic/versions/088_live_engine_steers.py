"""live_engine.steers: what a live engine's voice steers, on its row

Which delivery lines a live call's model takes (an accent, a tone) and
whether it takes the accent's locale were guessed from its vendor in
code. Each engine's row now says. A realtime engine already here takes
its vendor's list; a chain's TTS steers for it, so it holds none.

Revision ID: 088
Revises: 087
Create Date: 2026-12-08 00:00:00.000000

Proven by the column (``live_engine.steers``).
"""

from collections.abc import Sequence
import json

import sqlalchemy as sa

from alembic import op

revision: str = "088"
down_revision: str | None = "087"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("column", "live_engine", "steers")

# Frozen as they stood: a later change to the seeds is not this move's.
_OPENAI = [
    "accent",
    "emotion",
    "intonation",
    "impressions",
    "speed",
    "tone",
    "whispering",
]
_BY_VENDOR = {
    "openai": _OPENAI,
    "google": ["style", "tone", "emotion", "pace", "accent", "locale"],
}
# A realtime engine whose model the vendor serves (``served_by``).
_SET = (
    "UPDATE live_engine SET steers = :steers WHERE EXISTS (SELECT 1 FROM "
    "large_language_model m JOIN llm_org o ON o.id = m.served_by_org_id "
    "WHERE m.id = live_engine.llm_id AND m.mode = 'realtime' AND o.slug = :vendor)"
)


def upgrade() -> None:
    op.add_column(
        "live_engine",
        sa.Column("steers", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.get_bind().execute(
        sa.text(_SET),
        [
            {"vendor": vendor, "steers": json.dumps(steers)}
            for vendor, steers in _BY_VENDOR.items()
        ],
    )


def downgrade() -> None:
    with op.batch_alter_table("live_engine") as batch_op:
        batch_op.drop_column("steers")
