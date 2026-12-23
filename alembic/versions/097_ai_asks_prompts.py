"""Prompts nobody edited take the map of questions they answer

The finance assistant's prompt gained the one script for each question it is
often asked (``prompts.asked``). A prompt whose last history entry is the
seed's own takes the one its code has now; an edited one is kept.

Revision ID: 097
Revises: 096
Create Date: 2026-12-23 02:20:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "097"
down_revision = "096"
branch_labels = None
depends_on = None
aegis_stamp_signature = (
    "row",
    "agent_prompt_change",
    "note = 'The script for each question'",
)


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    rows = (
        bind.execute(
            sa.text(
                "SELECT a.id, a.slug, a.system_prompt, c.source, "
                "c.system_prompt AS kept FROM agent a "
                "LEFT JOIN agent_prompt_change c ON c.agent_id = a.id "
                "WHERE NOT EXISTS (SELECT 1 FROM agent_prompt_change later "
                "WHERE later.agent_id = a.id AND later.id > c.id)"
            )
        ).all()
        if {"agent", "agent_prompt_change"} <= tables
        else []
    )
    if rows:
        from app.services.ai.fixtures import agent_definitions

        now = {d["slug"]: d for d in agent_definitions()}
        for row in rows:
            seed = now.get(row.slug)
            if seed is None or seed["system_prompt"] == row.system_prompt:
                continue
            if row.source != "seed" or row.kept != row.system_prompt:
                why = "was edited" if row.source else "has no history to go by"
                print(f"Agent {row.slug}: its prompt {why}, so it is kept.")
                continue
            moved = {"id": row.id, "prompt": seed["system_prompt"]}
            bind.execute(
                sa.text(
                    "UPDATE agent SET system_prompt = :prompt, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                moved,
            )
            bind.execute(
                sa.text(
                    "INSERT INTO agent_prompt_change "
                    "(agent_id, system_prompt, source, note, created_at) VALUES "
                    "(:id, :prompt, 'seed', 'The script for each question', "
                    "CURRENT_TIMESTAMP)"
                ),
                moved,
            )


def downgrade() -> None:
    pass
