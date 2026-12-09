"""delivery rows: what each voice choice says, out of code

What a style and each dial told the speech model was a dict in code, and a
profile kept both its choices (``tts_delivery``, a JSON blob) and the text
they made (``tts_instructions``), put together once on save. Each choice
is now a row (a table per dial, ``voice_style`` for the styles) and a
profile holds keys into them, its instructions put together as it speaks.
A profile whose text was written by hand keeps it as ``extra``, no dial
picked.

Revision ID: 086
Revises: 085
Create Date: 2026-12-08 00:00:00.000000

Proven by the table (``voice_style``).
"""

from collections.abc import Sequence
import json

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision: str = "086"
down_revision: str | None = "085"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("table", "voice_style")

DIALS = ("pace", "energy", "emotion", "accent", "writes")
PICKED = ("style", *DIALS)
KEY = 16
SAVED = "SELECT id, tts_instructions, tts_delivery FROM voice_profile"
PICK = "UPDATE voice_profile SET {} WHERE id = :id".format(
    ", ".join(f"{column} = :{column}" for column in (*PICKED, "extra"))
)


def _key(name: str) -> sa.Column:
    return sa.Column(name, sqlmodel.sql.sqltypes.AutoString(length=KEY), nullable=False)


def upgrade() -> None:
    # The seeds' one home is the code that seeds a new table; calling it
    # keeps a second copy of the text out of this file.
    from app.services.ai.models.voice.delivery import seed_dial, seed_styles

    bind = op.get_bind()
    for dial in DIALS:
        op.create_table(
            f"voice_{dial}",
            _key("key"),
            sa.Column("text", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
            sa.Column("sort_order", sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint("key"),
        )
        seed_dial(bind, dial)
    op.create_table(
        "voice_style",
        _key("key"),
        sa.Column("label", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("affect", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("tone", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        _key("pace"),
        _key("energy"),
        _key("emotion"),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["pace"], ["voice_pace.key"]),
        sa.ForeignKeyConstraint(["energy"], ["voice_energy.key"]),
        sa.ForeignKeyConstraint(["emotion"], ["voice_emotion.key"]),
        sa.PrimaryKeyConstraint("key"),
    )
    seed_styles(bind)
    # Batch mode: SQLite cannot add a foreign key to a table in place.
    with op.batch_alter_table("voice_profile") as batch_op:
        for column in PICKED:
            batch_op.add_column(
                sa.Column(
                    column, sqlmodel.sql.sqltypes.AutoString(length=KEY), nullable=True
                )
            )
            batch_op.create_foreign_key(
                f"fk_voice_profile_{column}", f"voice_{column}", [column], ["key"]
            )
        batch_op.add_column(
            sa.Column("extra", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
    picks = [_picked(*row) for row in bind.execute(sa.text(SAVED))]
    if picks:
        bind.execute(sa.text(PICK), picks)
    with op.batch_alter_table("voice_profile") as batch_op:
        batch_op.drop_column("tts_delivery")
        batch_op.drop_column("tts_instructions")


def _picked(
    profile: int, instructions: str | None, choices: str | dict | None
) -> dict[str, object]:
    """A profile's keys: its saved choices where their text is what it
    holds, else its text as written by hand, no dial picked."""
    from app.services.ai.domains.voice.delivery import Delivery, compose

    picked = json.loads(choices) if isinstance(choices, str) else choices
    kept = {column: None for column in PICKED} | {"id": profile, "extra": instructions}
    if picked is None:
        return kept
    delivery = Delivery(**picked)
    if instructions not in (None, compose(delivery), compose(delivery, accent=False)):
        return kept
    return {column: getattr(delivery, column) for column in (*PICKED, "extra")} | {
        "id": profile
    }


def downgrade() -> None:
    from app.services.ai.domains.voice.delivery import Delivery, compose

    with op.batch_alter_table("voice_profile") as batch_op:
        batch_op.add_column(sa.Column("tts_instructions", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("tts_delivery", sa.JSON(), nullable=True))
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(f"SELECT id, extra, {', '.join(PICKED)} FROM voice_profile")
    ).mappings()
    said = []
    for row in rows:
        if row["pace"] is None:
            said.append({"id": row["id"], "said": row["extra"], "choices": None})
            continue
        delivery = Delivery(**{k: row[k] for k in (*PICKED, "extra")})
        said.append(
            {
                "id": row["id"],
                "said": compose(delivery),
                "choices": json.dumps(delivery.model_dump()),
            }
        )
    if said:
        bind.execute(
            sa.text(
                "UPDATE voice_profile SET tts_instructions = :said, "
                "tts_delivery = :choices WHERE id = :id"
            ),
            said,
        )
    with op.batch_alter_table("voice_profile") as batch_op:
        for column in reversed(PICKED):
            batch_op.drop_constraint(f"fk_voice_profile_{column}", type_="foreignkey")
            batch_op.drop_column(column)
        batch_op.drop_column("extra")
    op.drop_table("voice_style")
    for dial in reversed(DIALS):
        op.drop_table(f"voice_{dial}")
