"""voice_pronunciation rows: the stack's own names out of code

How a term is said was a list in code (``spoken.DEFAULTS``) with the saved
rows over it, so a term could be changed but never dropped. The rows are
now the whole list: the names the code held go in as rows where no row
holds that term yet, and a row already there (an edit) is kept.

Revision ID: 085
Revises: 084
Create Date: 2026-12-08 00:00:00.000000

Proven by a seeded name's row (``row``); a replay adds nothing.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "085"
down_revision: str | None = "084"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
aegis_stamp_signature = ("row", "voice_pronunciation", "key = 'traefik'")


def upgrade() -> None:
    # The seeds' one home is the code that seeds a new table; calling it
    # keeps a second copy of the list and its insert out of this file.
    from app.services.ai.models.voice.pronunciation import seed

    seed(op.get_bind())


def downgrade() -> None:
    """Nothing to undo: a seeded row is a row like any other."""
