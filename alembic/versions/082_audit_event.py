"""audit_event: the template's audit log (aegis-stack #2183)

One row per audited action (``AuditEmitter.emit``): who, what, to what,
from where. No key to ``user``: a row outlives the account it names.

Revision ID: 082
Revises: 081
Create Date: 2026-11-30 00:00:00.000000

Proven by the table (``audit_event``).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "082"
down_revision: str | None = "081"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("table", "audit_event")


def upgrade() -> None:
    op.create_table(
        "audit_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("event_type", sa.String(length=120), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_email", sa.String(length=320), nullable=True),
        sa.Column("target_type", sa.String(length=64), nullable=True),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("org_id", sa.Integer(), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("context", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index("ix_audit_event_at", "audit_event", ["at"], if_not_exists=True)
    op.create_index(
        "ix_audit_event_actor_email",
        "audit_event",
        ["actor_email"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_audit_event_actor_email", table_name="audit_event")
    op.drop_index("ix_audit_event_at", table_name="audit_event")
    op.drop_table("audit_event")
