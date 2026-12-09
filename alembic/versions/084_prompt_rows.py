"""answer_length rows, live_engine.voice_instructions: their text out of code

How long she answers was a dict in code (``prompts.ANSWER_LENGTHS``) read
by the key an agent row held; GPT-Live's voice manners were a constant
applied to every GPT-Live call. Each now has one home, its row: the
levels and the rule that closes them are ``answer_length`` rows the
agent's two length columns point at, and the manners are the GPT-Live
engines' ``voice_instructions``. The table is created as it was here and
filled by the model's seeding (``answer_length.seed``); the manners are
filled from the engine seed's text, once.

Revision ID: 084
Revises: 083
Create Date: 2026-12-08 00:00:00.000000

Proven by the table (``answer_length``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision: str = "084"
down_revision: str | None = "083"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("table", "answer_length")

# Every engine still without voice manners, with its catalog model.
UNTOLD = """
SELECT e.id, m.model_id FROM live_engine e
JOIN large_language_model m ON m.id = e.llm_id
WHERE e.voice_instructions IS NULL
"""
TELL = "UPDATE live_engine SET voice_instructions = :manners WHERE id = :id"


def upgrade() -> None:
    # The seeds' one home is the model; importing it keeps a second copy
    # of the text out of this file.
    from app.services.ai.domains.voice.live_engines import (
        GPT_LIVE_MANNERS,
        is_gpt_live,
    )
    from app.services.ai.models.answer_length import seed

    op.create_table(
        "answer_length",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sqlmodel.sql.sqltypes.AutoString(length=16), nullable=False),
        sa.Column("text", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_answer_length_key", "answer_length", ["key"], unique=True)
    seed(op.get_bind())
    # Batch mode: SQLite cannot add a foreign key to a table in place.
    with op.batch_alter_table("agent") as batch_op:
        batch_op.create_foreign_key(
            "fk_agent_answer_length", "answer_length", ["answer_length"], ["key"]
        )
        batch_op.create_foreign_key(
            "fk_agent_call_length", "answer_length", ["call_length"], ["key"]
        )
    with op.batch_alter_table("live_engine") as batch_op:
        batch_op.add_column(sa.Column("voice_instructions", sa.Text(), nullable=True))
    bind = op.get_bind()
    told = [
        {"id": engine, "manners": GPT_LIVE_MANNERS}
        for engine, model in bind.execute(sa.text(UNTOLD))
        if is_gpt_live(model)
    ]
    if told:
        bind.execute(sa.text(TELL), told)


def downgrade() -> None:
    with op.batch_alter_table("live_engine") as batch_op:
        batch_op.drop_column("voice_instructions")
    with op.batch_alter_table("agent") as batch_op:
        batch_op.drop_constraint("fk_agent_call_length", type_="foreignkey")
        batch_op.drop_constraint("fk_agent_answer_length", type_="foreignkey")
    op.drop_table("answer_length")
