"""agent.deployment_id: an agent runs on a deployment, not a model name

An agent's model was a bare name, read against whichever provider was
active: the chat on a local model sent every background agent there too,
and a pin could not reach another provider (aegis-stack #2209). A
deployment is one model and the provider serving it. Each pin is carried
over to the deployment of the model's own serving org, else its only one;
a name the catalog does not know is dropped (it could not be called), and
that agent follows the active model.

Revision ID: 081
Revises: 080
Create Date: 2026-11-28 21:30:00.000000

Proven by the old column's absence (``no_column``).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "081"
down_revision: str | None = "080"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("no_column", "agent", "model_id")

# The pinned model's deployment: its serving org's first, else any.
CARRY_OVER = """
UPDATE agent SET deployment_id = (
    SELECT d.id FROM llm_deployment d
    JOIN large_language_model m ON m.id = d.llm_id
    WHERE m.model_id = agent.model_id
    ORDER BY (d.org_id = m.served_by_org_id) DESC, d.id
    LIMIT 1
) WHERE model_id IS NOT NULL
"""

# Back to a name: the deployment's model.
CARRY_BACK = """
UPDATE agent SET model_id = (
    SELECT m.model_id FROM llm_deployment d
    JOIN large_language_model m ON m.id = d.llm_id
    WHERE d.id = agent.deployment_id
) WHERE deployment_id IS NOT NULL
"""


def upgrade() -> None:
    # Batch mode: SQLite cannot add a foreign key to a table in place.
    with op.batch_alter_table("agent") as batch_op:
        batch_op.add_column(sa.Column("deployment_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_agent_deployment", "llm_deployment", ["deployment_id"], ["id"]
        )
        batch_op.create_index("ix_agent_deployment_id", ["deployment_id"])
    op.execute(sa.text(CARRY_OVER))
    with op.batch_alter_table("agent") as batch_op:
        batch_op.drop_index("ix_agent_model_id")
        batch_op.drop_column("model_id")


def downgrade() -> None:
    with op.batch_alter_table("agent") as batch_op:
        batch_op.add_column(sa.Column("model_id", sa.String(), nullable=True))
        batch_op.create_index("ix_agent_model_id", ["model_id"])
    op.execute(sa.text(CARRY_BACK))
    with op.batch_alter_table("agent") as batch_op:
        batch_op.drop_index("ix_agent_deployment_id")
        batch_op.drop_constraint("fk_agent_deployment", type_="foreignkey")
        batch_op.drop_column("deployment_id")
