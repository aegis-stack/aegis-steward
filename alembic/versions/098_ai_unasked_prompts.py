"""Prompts nobody edited take the rule that a question is answered, not filed

The map of questions (``prompts.asked``) said "the Venmo was dinner" as one way
to put a question, and it was filed as if they had said it. A prompt whose
last history entry is the seed's own takes the one its code has now; an edited
one is kept.

Revision ID: 098
Revises: 097
Create Date: 2026-12-23 18:00:00.000000

"""

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "098"
down_revision = "097"
branch_labels = None
depends_on = None
aegis_stamp_signature = (
    "row",
    "agent_prompt_change",
    "note = 'A question is answered, not filed'",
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
                    "(:id, :prompt, 'seed', 'A question is answered, not filed', "
                    "CURRENT_TIMESTAMP)"
                ),
                moved,
            )


def downgrade() -> None:
    pass
