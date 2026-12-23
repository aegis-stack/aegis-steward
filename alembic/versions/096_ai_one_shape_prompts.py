"""Prompts nobody edited take the one shape every agent has

The template's revision, which moves a prompt whose last history entry is the
seed's own. Here three were moved by hand each time the code's changed
(``agents prompt set``), so their history says edited while their words are
the code's: those texts are known by their digest (``SHIPPED``) and move too.
Any other wording is kept.

Revision ID: 096
Revises: 095
Create Date: 2026-12-22 23:32:56.417106

"""

from hashlib import sha256

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "096"
down_revision = "095"
branch_labels = None
depends_on = None
aegis_stamp_signature = (
    "row",
    "agent_prompt_change",
    "note = 'One shape for every agent'",
)

# sha256 of a prompt this app shipped, and set on its row by command.
SHIPPED = {
    "63bb4ae585024e0fd00cff0b675f127d4364e56dc34bee4477ff306720e1ab81",  # assistant
    # finance-assistant: as committed, and as set the same day (", by month")
    "a906d2830495588b0271ab034715dd1d451a421b3a9a435195da7339805c9adf",
    "6bf51e4cf8bf871e5ca92725bc5edc5f7688c7441e7ac402b0d55d922255400d",
    "552ab3c9dbef643e55df9b028695ae9736e37801f021dad3591f8899bef6500c",  # finance-voice
}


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
            shipped = sha256(row.system_prompt.encode()).hexdigest() in SHIPPED
            if not shipped and (row.source != "seed" or row.kept != row.system_prompt):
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
                    "(:id, :prompt, 'seed', 'One shape for every agent', "
                    "CURRENT_TIMESTAMP)"
                ),
                moved,
            )
            if row.slug == "finance-assistant" and "draw_card" in seed["tools"]:
                bind.execute(
                    sa.text(
                        "INSERT INTO agent_tool (agent_id, tool_id) "
                        "SELECT :id, t.id FROM tool t WHERE t.name = 'draw_card' "
                        "AND NOT EXISTS (SELECT 1 FROM agent_tool held "
                        "WHERE held.agent_id = :id AND held.tool_id = t.id)"
                    ),
                    {"id": row.id},
                )


def downgrade() -> None:
    pass
