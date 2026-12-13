"""Steward's data, out of one instance and into another.

The household's data is what the ``PORTABLE`` services own: the ledger
and the insurance (finance), the documents, the mail and the matters
(documents). How a copy of the app is set up (its users, chats, prompts,
voice, queue) stays where it is. A backup, a move to the cloud and
catching a laptop up to the server are the same archive.

The archive is gzipped JSONL and is written and read from the model
metadata rather than a hand-kept list of tables, so a new model or column
in those services travels without anyone remembering to add it here. One
header line names the format and the tables; every line after it is one
row, and then one stored file each row names:

    {"table": "finance_account", "row": {...}}
    {"file": "sha256/ab/cd/...", "data": "<base64>"}

Rows keep their primary keys, because half the meaning is in what points
at what. Values that JSON has no word for (dates, decimals, bytes) are
written as strings and read back through the column's own type. Files are
content-keyed, so a restore puts each one back under the key it had.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import date, datetime, time
from decimal import Decimal
import gzip
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from sqlalchemy import Table, bindparam, delete, insert, inspect, select, update
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.ownership import SERVICE, owner
from app.core.storage import CACHE_DIR, KEY_IN_TEXT, get_storage

# The services whose rows are the household's data, each with the folders
# that say they are part of it (``PART_OF``). No foreign key crosses the
# edge of this set (``test_no_key_crosses_the_edge``), so it moves as one
# piece.
PORTABLE = ("finance", "documents")
# A download's name: what the export job wrote under ``export_dir``.
DOWNLOAD = re.compile(r"^[0-9a-f]{32}\.jsonl\.gz$")
FORMAT = "aegis-finance-export"  # the name version 1 shipped under
VERSION = 2  # reads back to 1: finance alone, with no files
# Rows per executemany. Big enough that 275,000 import-audit rows are a
# handful of round trips, small enough that none of it is held twice.
CHUNK = 2000


def export_dir() -> Path:
    """Where Export everything leaves an archive for its one download: on
    the volume every app container shares, as a file, because one holds
    every stored file and is too big to pass around as bytes."""
    from app.core.config import settings

    return Path(settings.STORAGE_ROOT) / CACHE_DIR / "exports"


async def export_for_download(session: AsyncSession) -> tuple[str, dict[str, int], int]:
    """Export into ``export_dir`` for one download. Returns its name (one
    ``DOWNLOAD`` matches), the rows per table and the files.

    Written under a ``.partial`` name and renamed once whole, so a run cut
    off mid-write is never served. Anything older than the job record that
    links it (never downloaded, or cut off) is cleared first: each is a
    whole copy of everything, unencrypted.
    """
    from app.services.system.job_store import KEEP_SECONDS

    folder = export_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stale = datetime.now().timestamp() - KEEP_SECONDS
    for old in folder.iterdir():
        if old.stat().st_mtime < stale:
            old.unlink(missing_ok=True)
    name = f"{uuid4().hex}.jsonl.gz"
    partial = folder / f"{name}.partial"
    try:
        counts, files = await export_archive(session, partial)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    partial.replace(folder / name)
    return name, counts, files


def finished_export(name: str) -> Path | None:
    """The whole archive ``export_for_download`` named ``name``, found in
    ``export_dir``'s own listing: the path is never built from the name a
    request sent, so nothing else on the volume is reachable through it."""
    folder = export_dir()
    if not DOWNLOAD.match(name) or not folder.is_dir():
        return None
    return next((path for path in folder.iterdir() if path.name == name), None)


def portable_tables() -> list[Table]:
    """Every table a ``PORTABLE`` service defines, parents before children.

    ``sorted_tables`` is SQLAlchemy's own dependency sort, so a restore
    inserts in an order the foreign keys can accept — except for the
    links a transaction makes to another transaction (a transfer pair,
    a canonical row), which no table order can satisfy. Those are why a
    restore defers constraint checking rather than trusting the order.
    """
    from app.core.model_registry import import_all_models

    import_all_models()
    owned = set()
    for mapper in SQLModel._sa_registry.mappers:
        found = owner(mapper.class_.__module__)
        if found and found.kind == SERVICE and found.name in PORTABLE:
            owned.add(mapper.local_table)
    return [table for table in SQLModel.metadata.sorted_tables if table in owned]


def _encode(value: Any) -> Any:
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value


def _decode(value: Any, column: Any) -> Any:
    """A JSON value back into what its column holds."""
    if value is None:
        return None
    try:
        python_type = column.type.python_type
    except NotImplementedError:  # a type that never round-trips through JSON
        return value
    if python_type is datetime and isinstance(value, str):
        return datetime.fromisoformat(value)
    if python_type is date and isinstance(value, str):
        return date.fromisoformat(value)
    if python_type is time and isinstance(value, str):
        return time.fromisoformat(value)
    if python_type is Decimal and isinstance(value, str):
        return Decimal(value)
    if python_type is bytes and isinstance(value, str):
        return base64.b64decode(value)
    return value


async def reflect(
    session: AsyncSession, tables: list[Table]
) -> dict[str, dict[str, Any]]:
    """What this database actually has: columns and foreign keys per table.

    Reflected, not read off the models, and for both directions. An
    export usually reads an OLDER instance than the code doing the
    reading — that is what moving a ledger between instances means. And a
    migration may declare keys the model never did: the transaction table
    carries twelve foreign keys in the schema and seven in the class, and
    it is the schema that refuses a bad row.
    """
    connection = await session.connection()
    wanted = [(table.name, table.schema) for table in tables]

    def _read(sync_connection: Any) -> dict[str, dict[str, Any]]:
        inspector = inspect(sync_connection)
        found: dict[str, dict[str, Any]] = {}
        for name, schema in wanted:
            if not inspector.has_table(name, schema=schema):
                continue
            columns = {
                column["name"]: bool(column["nullable"])
                for column in inspector.get_columns(name, schema=schema)
            }
            keys: dict[str, tuple[str, str]] = {}
            for key in inspector.get_foreign_keys(name, schema=schema):
                for local, remote in zip(
                    key["constrained_columns"], key["referred_columns"], strict=False
                ):
                    keys[local] = (key["referred_table"], remote)
            found[name] = {"columns": columns, "keys": keys}
        return found

    return await connection.run_sync(_read)


async def export_archive(
    session: AsyncSession, path: Path
) -> tuple[dict[str, int], int]:
    """Write every portable row, then every file they name, to ``path``.
    Returns rows per table, and the files written.

    Streamed a chunk at a time: the transaction and import-audit tables
    run to hundreds of thousands of rows, and none of them belongs in
    memory at once. Files go one at a time for the same reason.
    """
    counts: dict[str, int] = {}
    files = 0
    named: set[str] = set()
    tables = portable_tables()
    # Level 6, not gzip's 9: most of the bytes are files already
    # compressed (PDFs, images), where 9 buys nothing for its CPU.
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=6) as archive:
        header = {
            "format": FORMAT,
            "version": VERSION,
            "created_at": datetime.now().astimezone().isoformat(),
            "tables": [table.name for table in tables],
        }
        archive.write(json.dumps(header) + "\n")
        shape = await reflect(session, tables)
        for table in tables:
            live = shape.get(table.name, {}).get("columns", {})
            columns = [column for column in table.columns if column.name in live]
            if not columns:
                continue
            written = 0
            result = await session.stream(
                select(*columns).execution_options(yield_per=CHUNK)
            )
            async for row in result:
                payload = {key: _encode(value) for key, value in row._mapping.items()}
                line = json.dumps({"table": table.name, "row": payload})
                named.update(KEY_IN_TEXT.findall(line))
                archive.write(line + "\n")
                written += 1
            if written:
                counts[table.name] = written
        storage = get_storage()
        for key in sorted(named):
            data = await storage.get(key)
            if data is None:  # named, never stored: nothing to carry
                continue
            # In pieces: base64 needs no JSON escaping, and a scan is
            # held once, not once more per string built around it.
            archive.write(f'{{"file": "{key}", "data": "')
            archive.write(base64.b64encode(data).decode())
            archive.write('"}\n')
            files += 1
    return counts, files


def read_header(path: Path) -> dict[str, Any]:
    """The archive's first line, so a restore can refuse a file that is
    not one of ours before it deletes anything."""
    try:
        with gzip.open(path, "rt", encoding="utf-8") as archive:
            header = json.loads(archive.readline() or "{}")
    except (OSError, ValueError):  # not gzip, or not JSON
        header = {}
    if header.get("format") != FORMAT:
        raise ValueError(f"{path.name} is not an {FORMAT} archive.")
    if header.get("version") not in range(1, VERSION + 1):
        raise ValueError(
            f"{path.name} is version {header.get('version')}; this reads 1 to {VERSION}."
        )
    return header


def _entries(path: Path) -> Iterator[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as archive:
        archive.readline()  # the header, already read and checked
        for line in archive:
            if line.strip():
                yield json.loads(line)


async def _apply_deferred(
    session: AsyncSession, table: Table, rows: list[dict[str, Any]]
) -> None:
    """Set the self-references held back during the load."""
    if not rows:
        return
    keys = list(table.primary_key.columns)
    if len(keys) != 1:  # every self-referencing table has a simple key
        return
    columns = [name for name in rows[0] if name != "_pk"]
    statement = (
        update(table)
        .where(keys[0] == bindparam("_pk"))
        .values({name: bindparam(name) for name in columns})
    )
    for at in range(0, len(rows), CHUNK):
        await session.execute(statement, rows[at : at + CHUNK])


async def restore_archive(
    session: AsyncSession, path: Path, *, replace: bool = False
) -> tuple[dict[str, int], int, dict[str, int]]:
    """Load an archive written by ``export_archive``.

    Returns the rows loaded per table, the files put back, and the repairs
    made on the way.

    ``replace`` empties the tables the archive carries first (children
    before parents), and only those: a finance-only archive leaves the
    documents where they are. Without it the load is additive and a
    primary key that is already taken fails, which is the honest outcome
    — two ledgers merged by luck is worse than a refusal.

    Two things no insert order can fix happen here. A reference that
    points forward or at its own table (a transfer's two transactions
    name each other; a transaction names the transfer group it belongs
    to) is left empty and set once every row exists. And a reference with
    nothing at the end of it — a transaction filed under a recurring
    stream someone deleted, which the source tolerated because a database
    only enforces the keys it was given — is dropped and counted rather
    than failing the whole load. Nothing but the pointer is lost.
    """
    carried = set(read_header(path)["tables"])
    tables = {table.name: table for table in portable_tables()}
    position = {name: index for index, name in enumerate(tables)}
    shape = await reflect(session, list(tables.values()))

    keys_by_table: dict[str, dict[str, tuple[str, str, bool]]] = {}
    deferred_columns: dict[str, dict[str, tuple[str, str]]] = {}
    for name, table_shape in shape.items():
        nullable = table_shape["columns"]
        keys_by_table[name] = {
            local: (target, remote, nullable.get(local, True))
            for local, (target, remote) in table_shape["keys"].items()
        }
        deferred_columns[name] = {
            local: (target, remote)
            for local, (target, remote) in table_shape["keys"].items()
            if nullable.get(local, True)
            and position.get(target, -1) >= position.get(name, 0)
        }

    referenced: dict[str, set[str]] = {}
    for keys in keys_by_table.values():
        for target, remote, _ in keys.values():
            referenced.setdefault(target, set()).add(remote)
    seen: dict[tuple[str, str], set[Any]] = {
        (table_name, column): set()
        for table_name, columns in referenced.items()
        for column in columns
    }
    deferred: dict[str, list[dict[str, Any]]] = {}
    repairs: dict[str, int] = {}

    if replace:
        for table in reversed(tables.values()):
            if table.name in carried:
                await session.execute(delete(table))

    counts: dict[str, int] = {}
    files = 0
    pending: list[dict[str, Any]] = []
    current: str | None = None
    storage = get_storage()
    for entry in _entries(path):
        if "file" in entry:
            # A content key: one already held is this same file.
            if not await storage.exists(entry["file"]):
                await storage.put(base64.b64decode(entry["data"]))
            files += 1
            continue
        name, row = entry["table"], entry["row"]
        table = tables.get(name)
        if table is None or name not in shape:  # a table this build lacks
            continue
        if name != current and pending and current:
            await _flush(session, tables[current], pending)
            pending = []
        current = name
        values = {
            key: _decode(value, table.columns[key])
            for key, value in row.items()
            if key in table.columns
        }

        held = {
            column: values.pop(column)
            for column in deferred_columns[name]
            if values.get(column) is not None
        }
        orphaned = False
        for column, (target, remote, nullable) in keys_by_table[name].items():
            value = values.get(column)
            if value is None or value in seen.get((target, remote), ()):
                continue
            if nullable:
                values[column] = None
            else:
                orphaned = True
            repairs[f"{name}.{column}"] = repairs.get(f"{name}.{column}", 0) + 1
        if orphaned:
            continue

        primary = list(table.primary_key.columns)
        if held:
            held["_pk"] = values[primary[0].name]
            deferred.setdefault(name, []).append(held)
        for column in deferred_columns[name]:
            values.setdefault(column, None)
        for column in referenced.get(name, ()):
            if column in values:
                seen[(name, column)].add(values[column])
        pending.append(values)
        counts[name] = counts.get(name, 0) + 1
        if len(pending) >= CHUNK:
            await _flush(session, table, pending)
            pending = []
    if pending and current:
        await _flush(session, tables[current], pending)

    for name, rows in deferred.items():
        kept: list[dict[str, Any]] = []
        for row in rows:
            # Every column the table holds back, on every row: one
            # statement sets them all, so no row may name fewer. A link
            # this row never had was inserted empty and stays so.
            repaired: dict[str, Any] = dict.fromkeys(deferred_columns[name])
            repaired["_pk"] = row["_pk"]
            for column, value in row.items():
                if column == "_pk":
                    continue
                target, remote = deferred_columns[name][column]
                if value in seen.get((target, remote), ()):
                    repaired[column] = value
                else:
                    repaired[column] = None
                    key = f"{name}.{column}"
                    repairs[key] = repairs.get(key, 0) + 1
            kept.append(repaired)
        await _apply_deferred(session, tables[name], kept)
    await session.commit()
    return counts, files, repairs


async def _flush(
    session: AsyncSession, table: Table, rows: list[dict[str, Any]]
) -> None:
    if rows:
        await session.execute(insert(table), rows)
