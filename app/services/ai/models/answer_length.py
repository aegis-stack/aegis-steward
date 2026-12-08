"""How long she answers, as rows: an agent's level for typed turns
(``Agent.answer_length``) and for calls (``Agent.call_length``), each a
key here. People read faster than they listen, so calls default shorter.

The ``RULE`` row closes every level (``prompts.length_section``): it is
not a level an agent can take. The seeds fill a new table once, on
its creation (``create_all`` or the migration that adds it); after that
the rows are the only home of the text.
"""

from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, Table, event
from sqlmodel import Field, SQLModel

DEFAULT_ANSWER_LENGTH = "normal"
DEFAULT_CALL_LENGTH = "brief"
RULE = "rule"
LENGTH_KEY = 16


class AnswerLength(SQLModel, table=True):
    """One level's text, or the ``RULE``."""

    __tablename__ = "answer_length"

    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(unique=True, index=True, max_length=LENGTH_KEY)
    text: str
    sort_order: int = 0


SEEDS: tuple[dict[str, Any], ...] = (
    {
        "key": DEFAULT_CALL_LENGTH,
        "text": "A sentence or two, the answer first: no lead-in and no "
        "restating the question. When a card shows the detail, say what it "
        "means and stop.",
        "sort_order": 0,
    },
    {
        "key": DEFAULT_ANSWER_LENGTH,
        "text": "The answer first, then as much as the question needs: a quick "
        "question gets a sentence or two, a how or why question a short "
        "explanation with its reasons. No lead-in.",
        "sort_order": 1,
    },
    {
        "key": "detailed",
        "text": "The answer first, then all of it: walk it through end to end "
        "with the reasons and the figures behind it, in one reply, not a step "
        "a turn.",
        "sort_order": 2,
    },
    {
        "key": RULE,
        "text": "Never close by offering to say more. What you wrote before a "
        "tool call was already read: after its result, add only what the "
        "result changed, never the same answer again. This decides how long "
        "you answer, over anything above.",
        "sort_order": 3,
    },
)
# The seeds' text by key: what a length reads as with no table to ask.
SEEDED: dict[str, str] = {seed["key"]: seed["text"] for seed in SEEDS}


# The columns a seed fills, fixed: a migration seeding through the model
# would write a column a later revision adds, before that revision runs.
SEEDING = sa.table(
    "answer_length", sa.column("key"), sa.column("text"), sa.column("sort_order")
)


def seed(connection: Connection) -> None:
    """A new table starts with the seeds: an agent's level is a key here.
    Runs when the table is made (``create_all``, revision 084), never
    again."""
    connection.execute(SEEDING.insert(), list(SEEDS))


@event.listens_for(AnswerLength.__table__, "after_create")
def _seed(table: Table, connection: Connection, **_kw: Any) -> None:
    seed(connection)
