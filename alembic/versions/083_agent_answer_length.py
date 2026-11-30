"""agent.answer_length, agent.call_length: how long she answers (aegis-stack #2219)

An agent answers at a length set for typed turns and one for calls
(``prompts.ANSWER_LENGTHS``): normal and brief, since people read faster
than they listen. Every agent takes those defaults.

Revision ID: 083
Revises: 082
Create Date: 2026-11-30 00:00:00.000000

Proven by the column (``call_length``).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "083"
down_revision: str | None = "082"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("column", "agent", "call_length")


def upgrade() -> None:
    with op.batch_alter_table("agent", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "answer_length",
                sa.String(length=16),
                nullable=False,
                server_default="normal",
            )
        )
        batch_op.add_column(
            sa.Column(
                "call_length",
                sa.String(length=16),
                nullable=False,
                server_default="brief",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("agent", schema=None) as batch_op:
        batch_op.drop_column("call_length")
        batch_op.drop_column("answer_length")
