"""mcp_client: the apps that registered to sign people in over MCP

A client given only the URL registers itself before its first sign-in
(OAuth), and is known by the id it was given from then on
(``app/components/mcp/oauth.py``). A token keeps the client it was signed
in for (``mcp_token.client_id``): the client revokes its own, and signing
in again retires the last one.

Revision ID: 094
Revises: 093
Create Date: 2026-12-15 00:00:00.000000

Proven by the table (``mcp_client``).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "094"
down_revision: str | None = "093"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("table", "mcp_client")


def upgrade() -> None:
    op.create_table(
        "mcp_client",
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("info", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("client_id"),
        if_not_exists=True,
    )
    op.add_column(
        "mcp_token", sa.Column("client_id", sa.String(length=64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("mcp_token", "client_id")
    op.drop_table("mcp_client")
