"""Reads for the document store: one document, a page of them, and the
labels and totals over them. Writes stay in ``service.py``.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from sqlalchemy import String, cast, exists, func, literal
from sqlalchemy.orm import aliased
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.documents.models import (
    Document,
    DocumentPage,
    DocumentSummary,
    DocumentTag,
)
from app.services.shared.queries import owner_filters, within


async def document_by_content(
    db: AsyncSession, key: str, *, owner_user_id: int | None = None
) -> Document | None:
    """The live document holding these bytes, if there is one."""
    digest = key.rsplit("/", 1)[-1]
    query = select(Document).where(
        Document.content_hash == digest, Document.deleted_at.is_(None)
    )
    query = query.where(*owner_filters(Document.owner_user_id, owner_user_id))
    return (await db.exec(query)).first()


async def unfiled_documents(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> list[int]:
    """Live documents filed under nobody and nothing: no sender, no
    account. What a new fact reads again (``reading.filing``)."""
    from app.services.finance.constants import ACCOUNT_TAG_PREFIX
    from app.services.matters.models import PARTY_TAG_PREFIX

    filed = select(DocumentTag.document_id).where(
        col(DocumentTag.label).startswith(PARTY_TAG_PREFIX)
        | col(DocumentTag.label).startswith(ACCOUNT_TAG_PREFIX)
    )
    query = select(Document.id).where(
        Document.deleted_at.is_(None), col(Document.id).not_in(filed)
    )
    if owner_user_id is not None:
        query = query.where(Document.owner_user_id == owner_user_id)
    return [int(found) for found in (await db.exec(query.order_by(Document.id))).all()]


async def documents_holding(
    db: AsyncSession, key: str, *, owner_user_id: int | None, since: date
) -> list[Document]:
    """Live documents that arrived since ``since`` and hold ``key`` in
    their metadata: the young paper still waiting for its row
    (``reading.checks_waiting``), found in SQL rather than by reading
    every row's JSON back."""
    query = select(Document).where(
        col(Document.deleted_at).is_(None),
        col(Document.created_at) >= datetime.combine(since, time.min),
        col(Document.meta_data)[key].as_string().is_not(None),
    )
    if owner_user_id is not None:
        query = query.where(Document.owner_user_id == owner_user_id)
    return list((await db.exec(query)).all())


async def document_by_id(
    db: AsyncSession, document_id: int, *, owner_user_id: int | None = None
) -> Document | None:
    query = select(Document).where(
        Document.id == document_id, Document.deleted_at.is_(None)
    )
    query = query.where(*owner_filters(Document.owner_user_id, owner_user_id))
    return (await db.exec(query)).first()


async def documents_by_ids(
    db: AsyncSession, document_ids: list[int], *, owner_user_id: int | None = None
) -> dict[int, Document]:
    """Several documents by id, in one query, keyed by id.

    ``document_by_id`` asked one at a time, which is a query per SOURCE
    on a matter's answer sheet - and a sheet cites a statement per ask
    (2026-09-18). Missing or deleted ids are simply absent from the map.
    """
    if not document_ids:
        return {}
    query = select(Document).where(
        Document.id.in_(set(document_ids)), Document.deleted_at.is_(None)
    )
    if owner_user_id is not None:
        query = query.where(Document.owner_user_id == owner_user_id)
    return {row.id: row for row in (await db.exec(query)).all() if row.id is not None}


def _has_tag(label: Any) -> Any:
    """This document carries a tag whose label matches ``label``."""
    return exists().where(DocumentTag.document_id == Document.id, label)


def _shelf_where(
    *,
    owner_user_id: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
    channel: str | None = None,
    include_superseded: bool = False,
    title: str | None = None,
    untagged: str | None = None,
) -> list[Any]:
    """The conditions a listing of live documents narrows by, for its
    page and for every count of it: a filter on one and not the other is
    a total that lies. Tags and versions are asked per document (EXISTS,
    on their indexes), never as an IN over every tag or every version on
    the shelf."""
    where: list[Any] = [Document.deleted_at.is_(None)]
    if owner_user_id is not None:
        where.append(Document.owner_user_id == owner_user_id)
    if kind is not None:
        where.append(Document.kind == kind)
    if tag is not None:
        where.append(_has_tag(DocumentTag.label == tag))
    if channel is not None:
        where.append(Document.channel == channel)
    if title:
        where.append(col(Document.title).ilike(f"%{title}%"))
    if untagged is not None:
        where.append(~_has_tag(col(DocumentTag.label).startswith(untagged)))
    if not include_superseded:
        newer = aliased(Document)
        where.append(
            ~exists().where(
                newer.supersedes_id == Document.id, newer.deleted_at.is_(None)
            )
        )
    return where


async def documents_by_kind(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
    title: str | None = None,
    untagged: str | None = None,
) -> dict[str, int]:
    """How many live documents of each kind match, most first: the whole
    match ``documents_page`` pages, not a page of it."""
    where = _shelf_where(
        owner_user_id=owner_user_id,
        kind=kind,
        tag=tag,
        title=title,
        untagged=untagged,
    )
    count = func.count()
    rows = (
        await db.exec(
            select(Document.kind, count)
            .where(*where)
            .group_by(Document.kind)
            .order_by(count.desc())
        )
    ).all()
    return {kind: int(n) for kind, n in rows}


async def documents_page(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
    channel: str | None = None,
    include_superseded: bool = False,
    title: str | None = None,
    untagged: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[Document], int]:
    """A page of live documents, newest first, plus the total.

    ``title`` is a case-insensitive part of the title; ``untagged`` leaves
    out documents carrying any tag that starts with it (no party on them).
    Both narrow before the page is cut, so the total counts what matched.

    By default only the head of each version chain is listed: a
    document another live document supersedes is reachable through
    that one, not beside it.
    """
    where = _shelf_where(
        owner_user_id=owner_user_id,
        kind=kind,
        tag=tag,
        channel=channel,
        include_superseded=include_superseded,
        title=title,
        untagged=untagged,
    )
    query = select(Document).where(*where)
    count_query = select(func.count()).select_from(Document).where(*where)
    total = (await db.exec(count_query)).one()
    rows = (
        await db.exec(
            query.order_by(Document.created_at.desc(), Document.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return list(rows), int(total)


async def store_summary(
    db: AsyncSession, *, owner_user_id: int | None = None
) -> DocumentSummary:
    """The ``DocumentSummary``: one grouped read and one count."""
    live = Document.deleted_at.is_(None)
    if owner_user_id is not None:
        live = live & (Document.owner_user_id == owner_user_id)
    by_kind = (
        await db.exec(
            select(
                Document.kind,
                func.count(),
                func.coalesce(func.sum(Document.byte_size), 0),
            )
            .where(live)
            .group_by(Document.kind)
        )
    ).all()
    month_start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    this_month = (
        await db.exec(
            select(func.count())
            .select_from(Document)
            .where(live, Document.received_at >= month_start)
        )
    ).one()
    return DocumentSummary(
        total=sum(int(n) for _, n, _ in by_kind),
        this_month=int(this_month),
        bytes=sum(int(b) for _, _, b in by_kind),
        by_kind={kind: int(n) for kind, n, _ in by_kind},
    )


async def tag_counts(
    db: AsyncSession,
    *,
    owner_user_id: int | None = None,
    since: datetime | None = None,
) -> list[tuple[str, int]]:
    """Every label in use on live documents (stored since ``since``, when
    given), most used first."""
    query = (
        select(DocumentTag.label, func.count())
        .join(Document, Document.id == DocumentTag.document_id)
        .where(Document.deleted_at.is_(None))
        .where(*within(Document.created_at, since, None))
    )
    query = query.where(*owner_filters(Document.owner_user_id, owner_user_id))
    rows = (
        await db.exec(
            query.group_by(DocumentTag.label).order_by(
                func.count().desc(), DocumentTag.label
            )
        )
    ).all()
    return [(str(label), int(n)) for label, n in rows]


async def tagged_with(db: AsyncSession, labels: list[str]) -> dict[str, list[int]]:
    """``{label: live document ids}`` for these labels in ONE query: the
    receipts on a page of transactions (#331), the inverse of
    ``tags_for_many``."""
    if not labels:
        return {}
    rows = (
        await db.exec(
            select(DocumentTag.label, DocumentTag.document_id)
            .join(Document, col(Document.id) == DocumentTag.document_id)
            .where(
                col(DocumentTag.label).in_(set(labels)), Document.deleted_at.is_(None)
            )
            .order_by(DocumentTag.document_id)
        )
    ).all()
    found: dict[str, list[int]] = {}
    for label, document_id in rows:
        found.setdefault(label, []).append(int(document_id))
    return found


async def tags_for_many(
    db: AsyncSession, document_ids: list[int]
) -> dict[int, list[str]]:
    """Tags for a page of documents in ONE query.

    A per-row lookup is the N+1 the house rules forbid, and a listing
    endpoint is exactly where it bites.
    """
    if not document_ids:
        return {}
    rows = (
        await db.exec(
            select(DocumentTag)
            .where(DocumentTag.document_id.in_(document_ids))
            .order_by(DocumentTag.document_id, DocumentTag.label)
        )
    ).all()
    grouped: dict[int, list[str]] = {}
    for row in rows:
        grouped.setdefault(row.document_id, []).append(row.label)
    return grouped


async def titles(db: AsyncSession, document_ids: set[int]) -> dict[int, str]:
    """Titles for a set of documents in ONE query, retired ones included
    (a finished run still names what it read)."""
    if not document_ids:
        return {}
    rows = (
        await db.exec(
            select(Document.id, Document.title).where(Document.id.in_(document_ids))  # type: ignore[union-attr]
        )
    ).all()
    return {doc_id: title for doc_id, title in rows if doc_id is not None}


async def tags_for(db: AsyncSession, document_id: int) -> list[str]:
    rows = (
        await db.exec(
            select(DocumentTag)
            .where(DocumentTag.document_id == document_id)
            .order_by(DocumentTag.label)
        )
    ).all()
    return [row.label for row in rows]


async def pages_for(
    db: AsyncSession, document_id: int, *, owner_user_id: int | None = None
) -> list[DocumentPage]:
    """Every extracted page of a document, in page order; none when it is
    not ``owner_user_id``'s."""
    query = select(DocumentPage).where(DocumentPage.document_id == document_id)
    if owner_user_id is not None:
        query = query.join(Document).where(
            *owner_filters(Document.owner_user_id, owner_user_id)
        )
    rows = (await db.exec(query.order_by(DocumentPage.page_number))).all()
    return list(rows)


async def pages_tagged(db: AsyncSession, label: str, kind: str) -> list[DocumentPage]:
    """Every extracted page of the live ``kind`` documents tagged ``label``,
    in page order: a case's statements, in one query."""
    rows = await db.exec(
        select(DocumentPage)
        .join(Document, col(Document.id) == DocumentPage.document_id)
        .join(DocumentTag, col(DocumentTag.document_id) == Document.id)
        .where(
            DocumentTag.label == label,
            Document.kind == kind,
            col(Document.deleted_at).is_(None),
        )
        .order_by(col(DocumentPage.document_id), col(DocumentPage.page_number))
    )
    return list(rows.all())


async def first_pages(
    db: AsyncSession, document_ids: list[int]
) -> dict[int, DocumentPage]:
    """Page 1 of each document, in one query: a photo's one page, as it
    was read, for the document it becomes a page of (#439)."""
    if not document_ids:
        return {}
    rows = await db.exec(
        select(DocumentPage).where(
            col(DocumentPage.document_id).in_(document_ids),
            DocumentPage.page_number == 1,
        )
    )
    return {row.document_id: row for row in rows.all()}


async def pictured(db: AsyncSession, document_ids: list[int]) -> set[int]:
    """Which of these documents have pictures of their pages: an approval
    card draws the page it cites only where there is one, and a mail filed
    as its text has none."""
    pages = await first_pages(db, document_ids)
    return {document_id for document_id, page in pages.items() if page.image_key}


async def page_for(
    db: AsyncSession, document_id: int, page_number: int
) -> DocumentPage | None:
    return (
        await db.exec(
            select(DocumentPage).where(
                DocumentPage.document_id == document_id,
                DocumentPage.page_number == page_number,
            )
        )
    ).first()


async def document_ids_by_tag_prefix(
    db: AsyncSession, prefix: str
) -> dict[str, list[int]]:
    """Every live document under each label starting with ``prefix``, in
    one query - the contacts tool asks for all parties' paper at once."""
    rows = (
        await db.exec(
            select(DocumentTag.label, DocumentTag.document_id)
            .join(Document, Document.id == DocumentTag.document_id)
            .where(col(DocumentTag.label).startswith(prefix))
            .where(col(Document.deleted_at).is_(None))
            .order_by(col(DocumentTag.document_id).desc())
        )
    ).all()
    grouped: dict[str, list[int]] = {}
    for label, document_id in rows:
        grouped.setdefault(str(label), []).append(int(document_id))
    return grouped


async def filed_accounts(
    db: AsyncSession, *, tag: str | None = None
) -> dict[int, list[dict[str, Any]]]:
    """The accounts each document (with ``tag``) is filed on, and whose each
    is (None: ours), in one query. A title says neither, and a parent's statement was read
    as missing for ours (2026-12-22)."""
    from app.services.finance.constants import ACCOUNT_TAG_PREFIX
    from app.services.finance.service import FinanceAccount, FinanceSubject

    label = literal(ACCOUNT_TAG_PREFIX) + cast(FinanceAccount.id, String)
    query = (
        select(
            DocumentTag.document_id,
            FinanceAccount.id,
            FinanceAccount.name,
            FinanceSubject.name,
        )
        .join(FinanceAccount, label == DocumentTag.label)
        .outerjoin(FinanceSubject, FinanceSubject.id == FinanceAccount.subject_id)
    )
    if tag is not None:
        also = aliased(DocumentTag)
        query = query.where(
            exists().where(
                also.document_id == DocumentTag.document_id, also.label == tag
            )
        )
    rows = await db.exec(query)
    filed: dict[int, list[dict[str, Any]]] = {}
    for document_id, account_id, name, whose in rows.all():
        on = {"account_id": account_id, "account": name, "whose": whose}
        filed.setdefault(document_id, []).append(on)
    return filed
