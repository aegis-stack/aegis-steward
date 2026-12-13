"""Steward's data out of one instance and into another, whole.

The ledger, the documents and their files, the mail, the matters and the
insurance: everything the household is, as opposed to how this copy of the
app is set up. These cover the round trip that moves it.
"""

from __future__ import annotations

from datetime import date
import gzip
import json
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.documents.models import Document
from app.services.finance.models import (
    FinanceAccount,
    FinanceCategory,
    FinanceTransaction,
)
from app.services.finance.service import FinanceService
from app.services.system import portability


async def _ledger(session: AsyncSession) -> tuple[int, int]:
    """A small ledger with the shapes that make a restore hard: a child
    category under a parent, and two transactions pointing at each other
    as a transfer pair."""
    service = FinanceService(session)
    checking = await service.create_manual_account(
        owner_user_id=None,
        name="CLASSIC CHECKING",
        account_type="checking",
        classification="asset",
    )
    card = await service.create_manual_account(
        owner_user_id=None,
        name="AMEX",
        account_type="credit_card",
        classification="liability",
    )
    await session.flush()

    parent = FinanceCategory(
        name="Utilities", slug="utilities", classification="expense"
    )
    session.add(parent)
    await session.flush()
    session.add(
        FinanceCategory(
            name="Water", slug="water", classification="expense", parent_id=parent.id
        )
    )

    out = FinanceTransaction(
        account_id=checking.id,
        date_=date(2026, 7, 1),
        amount=-20000,
        name="Payment",
        source="manual",
    )
    into = FinanceTransaction(
        account_id=card.id,
        date_=date(2026, 7, 1),
        amount=20000,
        name="Payment",
        source="manual",
    )
    session.add(out)
    session.add(into)
    await session.flush()
    # The link no insert order can satisfy: each row names the other.
    out.transfer_pair_transaction_id = into.id
    into.transfer_pair_transaction_id = out.id
    await session.commit()
    return out.id or 0, into.id or 0


@pytest.mark.asyncio
async def test_a_round_trip_brings_the_whole_ledger_back(
    async_db_session: AsyncSession, tmp_path: Path
) -> None:
    out_id, into_id = await _ledger(async_db_session)
    archive = tmp_path / "finance.jsonl.gz"

    written, _ = await portability.export_archive(async_db_session, archive)
    assert written["finance_account"] == 2
    assert written["finance_transaction"] == 2
    assert written["finance_category"] == 2

    read, _, repairs = await portability.restore_archive(
        async_db_session, archive, replace=True
    )
    assert read["finance_account"] == 2
    assert repairs == {}

    accounts = (await async_db_session.exec(select(FinanceAccount))).all()
    assert {a.name for a in accounts} == {"CLASSIC CHECKING", "AMEX"}
    # Keys survive, so what points at what still means something.
    pair = (
        await async_db_session.exec(
            select(FinanceTransaction).where(FinanceTransaction.id == out_id)
        )
    ).one()
    assert pair.transfer_pair_transaction_id == into_id
    child = (
        await async_db_session.exec(
            select(FinanceCategory).where(FinanceCategory.name == "Water")
        )
    ).one()
    parent = (
        await async_db_session.exec(
            select(FinanceCategory).where(FinanceCategory.name == "Utilities")
        )
    ).one()
    assert child.parent_id == parent.id


@pytest.mark.asyncio
async def test_the_archive_names_itself(
    async_db_session: AsyncSession, tmp_path: Path
) -> None:
    """A restore reads the header before it deletes anything."""
    archive = tmp_path / "finance.jsonl.gz"
    await portability.export_archive(async_db_session, archive)
    header = portability.read_header(archive)
    assert header["format"] == portability.FORMAT
    owned = {
        "finance_account",
        "insurance_policy",
        "document",
        "mail_message",
        "matter",
    }
    assert owned <= set(header["tables"])
    # How this copy is set up stays behind: its users, its chats, its queue.
    assert "user" not in header["tables"]
    assert "pending_change" not in header["tables"]

    stranger = tmp_path / "stranger.jsonl.gz"
    with gzip.open(stranger, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"format": "something else"}) + "\n")
    with pytest.raises(ValueError, match="not an aegis-finance-export"):
        portability.read_header(stranger)


@pytest.mark.asyncio
async def test_a_restore_without_replace_refuses_to_merge(
    async_db_session: AsyncSession, tmp_path: Path
) -> None:
    """Two ledgers merged by luck is worse than a refusal."""
    await _ledger(async_db_session)
    archive = tmp_path / "finance.jsonl.gz"
    await portability.export_archive(async_db_session, archive)
    with pytest.raises(Exception):
        await portability.restore_archive(async_db_session, archive)


@pytest.mark.asyncio
async def test_an_older_source_exports_what_it_has(tmp_path: Path) -> None:
    """The instance being read is usually a version behind the one
    reading it — that is what moving a ledger between instances means.
    A column it never had, or a table, is not an error."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    old = tmp_path / "old.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{old}")
    async with engine.begin() as connection:
        # One table, a handful of its columns, and nothing else.
        await connection.execute(
            text(
                "CREATE TABLE finance_account (id INTEGER PRIMARY KEY, "
                "name TEXT, account_type TEXT, classification TEXT)"
            )
        )
        await connection.execute(
            text(
                "INSERT INTO finance_account (id, name, account_type, "
                "classification) VALUES (1, 'AMEX', 'credit_card', 'liability')"
            )
        )
    archive = tmp_path / "old.jsonl.gz"
    async with AsyncSession(engine) as session:
        counts, _ = await portability.export_archive(session, archive)
    await engine.dispose()

    assert counts == {"finance_account": 1}
    rows = [
        json.loads(line)
        for line in gzip.open(archive, "rt", encoding="utf-8").read().splitlines()[1:]
    ]
    assert rows[0]["row"] == {
        "id": 1,
        "name": "AMEX",
        "account_type": "credit_card",
        "classification": "liability",
    }


@pytest.mark.asyncio
async def test_links_set_after_the_load_need_not_match_row_to_row(
    async_db_session: AsyncSession, tmp_path: Path
) -> None:
    """One transaction names its transfer pair, another only the copy it
    duplicates: each holds back a different set of links, and both come
    back (a real ledger failed here, 2026-12-13)."""
    out_id, _ = await _ledger(async_db_session)
    account_id = (
        await async_db_session.exec(
            select(FinanceTransaction.account_id).where(FinanceTransaction.id == out_id)
        )
    ).one()
    copy = FinanceTransaction(
        account_id=account_id,
        date_=date(2026, 7, 1),
        amount=-20000,
        name="Payment",
        source="manual",
        canonical_transaction_id=out_id,
    )
    async_db_session.add(copy)
    await async_db_session.commit()
    copy_id = copy.id
    archive = tmp_path / "steward.jsonl.gz"
    await portability.export_archive(async_db_session, archive)

    _, _, repairs = await portability.restore_archive(
        async_db_session, archive, replace=True
    )

    assert repairs == {}
    restored = (
        await async_db_session.exec(
            select(FinanceTransaction).where(FinanceTransaction.id == copy_id)
        )
    ).one()
    assert restored.canonical_transaction_id == out_id


def test_no_key_crosses_the_edge() -> None:
    """The archive moves as one piece only while no foreign key points
    into it from outside or out of it from inside: a restore with
    ``--replace`` would break the one, and drop the other."""
    from sqlmodel import SQLModel

    inside = set(portability.portable_tables())
    crossing = [
        f"{table.name}.{key.parent.name} -> {key.column.table.name}"
        for table in SQLModel.metadata.sorted_tables
        for key in table.foreign_keys
        if (table in inside) != (key.column.table in inside)
    ]
    assert crossing == []


@pytest.mark.asyncio
async def test_a_document_travels_with_its_file(
    async_db_session: AsyncSession, files: Any, tmp_path: Path
) -> None:
    """The row says where the bytes are; the archive carries the bytes,
    so the other instance's store has them too."""
    key = await files.put(b"%PDF the lease")
    async_db_session.add(
        Document(title="Lease", storage_key=key, content_hash=key.rsplit("/", 1)[1])
    )
    await async_db_session.commit()
    archive = tmp_path / "steward.jsonl.gz"
    await portability.export_archive(async_db_session, archive)

    await files.delete(key)
    read, files_read, _ = await portability.restore_archive(
        async_db_session, archive, replace=True
    )

    assert read["document"] == 1
    assert files_read == 1
    assert await files.get(key) == b"%PDF the lease"


@pytest.mark.asyncio
async def test_a_replace_empties_only_what_the_archive_carries(
    async_db_session: AsyncSession, files: Any, tmp_path: Path
) -> None:
    """A finance-only archive (version 1, before the rest travelled) must
    not take the documents with it."""
    key = await files.put(b"kept")
    async_db_session.add(Document(title="Kept", storage_key=key, content_hash="k"))
    await async_db_session.commit()
    archive = tmp_path / "finance.jsonl.gz"
    with gzip.open(archive, "wt", encoding="utf-8") as handle:
        header = {
            "format": portability.FORMAT,
            "version": 1,
            "tables": ["finance_account"],
        }
        handle.write(json.dumps(header) + "\n")

    await portability.restore_archive(async_db_session, archive, replace=True)

    kept = (await async_db_session.exec(select(Document))).all()
    assert [d.title for d in kept] == ["Kept"]


@pytest.mark.asyncio
async def test_an_export_for_download_clears_what_was_never_fetched(
    async_db_session: AsyncSession,
) -> None:
    """Each one is a whole copy of everything: one left past the job that
    links it is gone at the next export, and a fresh one is whole."""
    import os
    import time

    from app.services.system.job_store import KEEP_SECONDS

    folder = portability.export_dir()
    folder.mkdir(parents=True)
    forgotten = folder / "forgotten.jsonl.gz"
    forgotten.write_bytes(b"old")
    then = time.time() - KEEP_SECONDS - 60
    os.utime(forgotten, (then, then))

    name, _, _ = await portability.export_for_download(async_db_session)

    assert portability.DOWNLOAD.match(name)
    assert [path.name for path in folder.iterdir()] == [name]
    assert portability.read_header(folder / name)["version"] == portability.VERSION
    # Only that whole archive is served, never an unfinished or foreign one.
    assert portability.finished_export(name) == folder / name
    assert portability.finished_export(f"{name}.partial") is None
    assert portability.finished_export("../app.db") is None
