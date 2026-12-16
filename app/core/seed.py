"""Seed rows: insert what is missing by key, never touch what is there.

Startup seeds (currencies, import profiles, agents, memory modules, tool
rows) all share one rule: a row whose key is already present is left
alone, because everything seeded is editable afterwards and a reboot must
not undo that. One query finds what is present; the rest is added. Each
table seeded when it is made is registered (``SEEDED``), so a revision
that makes one seeds it too: ``op.create_table`` fires no ``after_create``.
"""

from collections.abc import Callable, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ColumnElement, Connection, Table, event
from sqlmodel import Session, SQLModel, col, select

# Each seeded table's seeder, by table name, in the order the models
# registered them (a table pointing at another's rows comes after it).
SEEDED: dict[str, Callable[[Connection], None]] = {}


def missing_rows(
    session: Session,
    model: type[SQLModel],
    key: str | tuple[str, ...],
    rows: Sequence[dict[str, Any]],
    *where: ColumnElement[bool],
) -> list[dict[str, Any]]:
    """The rows whose ``key`` value is not yet in ``model``'s table, each
    key once. A key of several columns (a link row's pair) is matched whole.

    ``where`` narrows what counts as present (system import profiles share
    names with user-owned ones, so only ownerless rows count).
    """
    keys = (key,) if isinstance(key, str) else key
    columns = [col(getattr(model, name)) for name in keys]
    wanted: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        wanted.setdefault(tuple(row[name] for name in keys), row)
    # ponytail: reads every present key; seeded tables are small. Narrow
    # by a join on the wanted keys if one grows.
    found = session.exec(select(*columns).where(*where)).all()
    present = {tuple(row) if len(keys) > 1 else (row,) for row in found}
    return [row for values, row in wanted.items() if values not in present]


def seed_rows(
    session: Session,
    model: type[SQLModel],
    key: str | tuple[str, ...],
    rows: Sequence[dict[str, Any]],
    *where: ColumnElement[bool],
) -> list[dict[str, Any]]:
    """Add the missing rows (see ``missing_rows``) and say which; the
    caller commits."""
    missing = missing_rows(session, model, key, rows, *where)
    session.add_all([model(**row) for row in missing])
    return missing


def seeded_on_create(
    table: Table, rows: Callable[[], list[dict[str, Any]]]
) -> Callable[[Connection], None]:
    """A seeder for a table of rows by ``key`` whose text is the app's to
    start with (a prompt, a line): on a connection it puts in each of
    ``rows()`` whose key has no row yet. It runs when the table is made
    (``create_all``, or a revision that makes it: its returned seeder, or
    ``SEEDED``), never at boot: a row removed would come back. It writes
    only the rows' own columns, fixed: a migration seeding through the
    model would write a column a later revision adds, before that revision
    runs."""

    def seed(connection: Connection) -> None:
        wanted = rows()
        fixed = sa.table(table.name, *(sa.column(name) for name in wanted[0]))
        held = set(connection.execute(sa.select(fixed.c.key)).scalars())
        if missing := [row for row in wanted if row["key"] not in held]:
            connection.execute(fixed.insert(), missing)

    event.listen(table, "after_create", lambda _t, connection, **_kw: seed(connection))
    SEEDED[table.name] = seed
    return seed
