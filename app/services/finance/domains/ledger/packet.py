"""Receipts leave with their transactions (#332).

A filtered register, exported: the rows (``transactions``), each row's
receipts as files under ``receipts/``, and for the HSA packet the claim
each charge paid (``claims``) with its EOB under ``eobs/``. Bulk export
is the top ask on Monarch's receipt scanning: for HSA records, for taxes,
and so the paper is never locked in.

Read once (``read_packet``, no file bytes), so the export dialog counts
and previews what the download will hold; the rows alone leave as one
CSV or JSON file, and a section with files makes it a zip.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
import json
import mimetypes
from typing import Any, Literal
import zipfile

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.formatting import safe_filename
from app.core.money import plain_dollars
from app.core.untrusted import defused
from app.services.finance.schemas import TransactionResponse

# What a reader can pick, in the order the dialog lists them.
SECTIONS = {
    "transactions": "Transactions",
    "receipts": "Receipts",
    "claims": "Claims & EOBs",
}
Format = Literal["csv", "json"]
FORMATS: dict[Format, str] = {"csv": "CSV", "json": "JSON"}
RECEIPTS = "receipts"
EOBS = "eobs"
TRANSACTION_COLUMNS = ["date", "payee", "amount", "category", "account"]
CLAIM_COLUMNS = ["claim", "service_on", "patient_owes", "transaction_id", "eob"]


def _file(folder: str, transaction_id: int, document: Any) -> str:
    """``receipts/12-Gas receipt.pdf``: the row it belongs to first, so a
    folder of them sorts with the CSV."""
    extension = mimetypes.guess_extension(document.media_type or "") or ""
    return f"{folder}/{transaction_id}-{safe_filename(document.title)}{extension}"


@dataclass(frozen=True)
class Packet:
    """One register's export, read: its rows and each file's place in the
    zip with the storage key it comes from."""

    transactions: list[dict[str, str]]
    claims: list[dict[str, str]]
    receipts: dict[str, str]
    eobs: dict[str, str]

    def counts(self) -> dict[str, int]:
        return {key: len(getattr(self, key)) for key in SECTIONS}

    @staticmethod
    def single(sections: set[str]) -> bool:
        """The rows alone leave as one file; anything else is a zip."""
        return sections == {"transactions"}

    def tables(
        self, sections: set[str]
    ) -> dict[str, tuple[list[str], list[dict[str, str]]]]:
        """Each chosen table by its name, with its columns: a row names its
        receipts and claim only when those leave with it."""
        columns = list(TRANSACTION_COLUMNS)
        if "receipts" in sections:
            columns.append("receipts")
        if "claims" in sections:
            columns.append("claim")
        tables = {}
        if "transactions" in sections:
            tables["transactions"] = (columns, self.transactions)
        if "claims" in sections and self.claims:
            tables["claims"] = (CLAIM_COLUMNS, self.claims)
        return tables

    def files(self, sections: set[str]) -> dict[str, str]:
        """Each chosen file's place in the zip, with its storage key."""
        return {
            **(self.receipts if "receipts" in sections else {}),
            **(self.eobs if "claims" in sections else {}),
        }

    def layout(self, sections: set[str], fmt: str) -> dict[str, tuple[str, str]]:
        """What the download holds, by path: ``("table", its name)`` or
        ``("file", its storage key)``."""
        return {f"{t}.{fmt}": ("table", t) for t in self.tables(sections)} | {
            path: ("file", key) for path, key in self.files(sections).items()
        }


def table_text(columns: list[str], rows: list[dict[str, str]], fmt: str) -> str:
    """A table as the file reads: CSV with its header, or JSON objects."""
    if fmt == "json":
        return json.dumps([{c: r[c] for c in columns} for r in rows], indent=2)
    out = io.StringIO()
    writer = csv.DictWriter(out, columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows({c: defused(r[c]) for c in columns} for r in rows)
    return out.getvalue()


async def read_packet(
    db: AsyncSession, items: list[TransactionResponse], *, owner_user_id: int | None
) -> Packet:
    from app.services.documents.service import documents_by_ids, tagged_with
    from app.services.finance.constants import transaction_tag
    from app.services.finance.domains.ledger.queries.accounts import account_names
    from app.services.insurance.service import InsuranceService

    ids = [t.id for t in items]
    names = await account_names(db, [t.account_id for t in items])
    filed = await tagged_with(db, [transaction_tag(i) for i in ids])
    claims = await InsuranceService(db).claims_paid_by(ids)
    documents = await documents_by_ids(
        db,
        [d for ids_ in filed.values() for d in ids_]
        + [c.document_id for c in claims if c.document_id],
        owner_user_id=owner_user_id,
    )

    receipts: dict[str, str] = {}
    receipt_files: dict[int, list[str]] = {}
    for txn in items:
        for doc_id in filed.get(transaction_tag(txn.id), []):
            if (doc := documents.get(doc_id)) is not None:
                name = _file(RECEIPTS, txn.id, doc)
                receipts[name] = doc.storage_key
                receipt_files.setdefault(txn.id, []).append(name)
    eobs: dict[str, str] = {}
    claim_rows = []
    for claim in claims:
        doc = documents.get(claim.document_id or 0)
        eob = ""
        if doc is not None and claim.paid_transaction_id:
            eob = _file(EOBS, claim.paid_transaction_id, doc)
            eobs[eob] = doc.storage_key
        claim_rows.append(
            {
                "claim": claim.claim_number or "",
                "service_on": claim.service_on.isoformat(),
                "patient_owes": plain_dollars(claim.patient_owes_cents),
                "transaction_id": str(claim.paid_transaction_id or ""),
                "eob": eob,
            }
        )
    by_txn = {int(c.paid_transaction_id or 0): c for c in claims}
    rows = [
        {
            "date": txn.date.isoformat(),
            "payee": txn.payee,
            "amount": plain_dollars(txn.amount),
            "category": txn.category or "",
            "account": names.get(txn.account_id, ""),
            "receipts": "; ".join(receipt_files.get(txn.id, [])),
            "claim": (c.claim_number or "") if (c := by_txn.get(txn.id)) else "",
        }
        for txn in items
    ]
    return Packet(rows, claim_rows, receipts, eobs)


async def packet_bytes(
    packet: Packet, sections: set[str], fmt: str
) -> tuple[str, bytes]:
    """The download: its name and its body."""
    from app.core.storage import get_storage

    tables = packet.tables(sections)
    layout = packet.layout(sections, fmt)
    if packet.single(sections):
        (name,) = layout
        return name, table_text(*tables["transactions"], fmt).encode()
    storage = get_storage()
    # Each stored file once, however many rows or claims it serves.
    keys = {ref for kind, ref in layout.values() if kind == "file"}
    stored = {key: await storage.get(key) for key in keys}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zipped:
        for path, (kind, ref) in layout.items():
            body = table_text(*tables[ref], fmt) if kind == "table" else stored[ref]
            zipped.writestr(path, body or b"")
    return "transactions-with-receipts.zip", buffer.getvalue()
