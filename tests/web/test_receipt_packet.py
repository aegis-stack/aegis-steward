"""Receipts leave with their transactions (#332).

The register's filtered rows export as one packet: the rows as a CSV,
each row's receipts as files beside it, and for an HSA, the claim each
charge paid with its EOB. Bulk export of receipts is the top ask on
Monarch's receipt scanning, for HSA records and to avoid lock-in.
"""

from __future__ import annotations

import csv
from datetime import date
import io
import json
import zipfile

from fastapi.testclient import TestClient
import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.documents.service import DocumentService
from app.services.finance.constants import transaction_tag
from app.services.finance.models import FinanceTransaction
from app.services.insurance.service import InsuranceService
from app.services.matters.service import PartyService
from tests.web import dom
from tests.web.conftest import Ledger
from tests.web.dom import none, one, text

EXPORT = "/transactions/export"
OPTIONS = f"{EXPORT}/options"


async def _gas(db: AsyncSession) -> int:
    row = (
        await db.exec(
            select(FinanceTransaction).where(FinanceTransaction.name == "Gas")
        )
    ).one()
    return int(row.id or 0)


async def _with_receipt_and_claim(db: AsyncSession, gas: int) -> tuple[int, int]:
    documents = DocumentService(db)
    receipt = await documents.ingest(
        b"%PDF-1.4 gas receipt", title="Gas receipt", media_type="application/pdf"
    )
    await documents.tag(int(receipt.id or 0), transaction_tag(gas))
    eob = await documents.ingest(
        b"%PDF-1.4 eob", title="EOB", media_type="application/pdf", kind="statement"
    )
    parties = PartyService(db)
    insurer = await parties.create(name="Delta Dental", kind="organization")
    patient = await parties.create(name="Sam Doe", kind="person")
    insurance = InsuranceService(db)
    policy = await insurance.create_policy(
        insurer_party_id=int(insurer.id or 0),
        covered_party_ids=[int(patient.id or 0)],
        kind="dental",
    )
    claim = await insurance.record_claim(
        policy_id=int(policy.id or 0),
        covered_party_id=int(patient.id or 0),
        service_on=date(2026, 9, 3),
        claim_number="C-77",
        patient_owes_cents=2000,
        document_id=int(eob.id or 0),
    )
    await insurance.mark_paid(int(claim.id or 0), gas, owner_user_id=None)
    await db.commit()
    return int(receipt.id or 0), int(eob.id or 0)


class TestThePacket:
    @pytest.mark.asyncio
    async def test_the_filtered_rows_leave_with_their_receipts_and_claims(
        self, client: TestClient, ledger: Ledger, async_db_session: AsyncSession
    ) -> None:
        gas = await _gas(async_db_session)
        await _with_receipt_and_claim(async_db_session, gas)

        answer = client.get(EXPORT, params={"q": "Gas"})

        assert answer.status_code == 200
        assert answer.headers["content-type"] == "application/zip"
        assert (
            'attachment; filename="transactions'
            in answer.headers["content-disposition"]
        )
        packet = zipfile.ZipFile(io.BytesIO(answer.content))
        names = sorted(packet.namelist())
        assert names == [
            "claims.csv",
            f"eobs/{gas}-EOB.pdf",
            f"receipts/{gas}-Gas receipt.pdf",
            "transactions.csv",
        ]
        (row,) = list(
            csv.DictReader(io.StringIO(packet.read("transactions.csv").decode()))
        )
        assert row["payee"] == "Gas" and row["amount"] == "-20.00"
        assert row["category"] == "Auto:Fuel" and row["account"] == "Visa"
        assert row["receipts"] == f"receipts/{gas}-Gas receipt.pdf"
        assert row["claim"] == "C-77"
        (claim,) = list(csv.DictReader(io.StringIO(packet.read("claims.csv").decode())))
        assert claim["claim"] == "C-77" and claim["patient_owes"] == "20.00"
        assert (
            claim["transaction_id"] == str(gas)
            and claim["eob"] == f"eobs/{gas}-EOB.pdf"
        )
        assert packet.read(f"receipts/{gas}-Gas receipt.pdf") == b"%PDF-1.4 gas receipt"

    def test_rows_without_paper_still_export(
        self, client: TestClient, ledger: Ledger
    ) -> None:
        answer = client.get(EXPORT, params={"q": "Market"})

        packet = zipfile.ZipFile(io.BytesIO(answer.content))
        assert packet.namelist() == ["transactions.csv"]
        rows = list(
            csv.DictReader(io.StringIO(packet.read("transactions.csv").decode()))
        )
        assert [r["amount"] for r in rows] == ["-30.00", "-15.00"]
        assert all(r["receipts"] == "" and r["claim"] == "" for r in rows)

    def test_the_register_asks_what_to_export_with_its_filters(
        self, client: TestClient, ledger: Ledger
    ) -> None:
        """A press used to drop a zip with no word of what was in it."""
        opener = one(client.get("/accounts/all?q=Gas").text, "[data-export]")
        assert opener.get("hx-get") == f"{OPTIONS}?q=Gas"

    def test_an_account_page_asks_for_its_own_rows(
        self, client: TestClient, ledger: Ledger
    ) -> None:
        card = one(client.get(f"/accounts/{ledger.card}").text, "[data-export]")
        assert card.get("hx-get") == f"{OPTIONS}?account_id={ledger.card}"


class TestScope:
    def test_an_account_page_exports_only_its_rows(
        self, client: TestClient, ledger: Ledger
    ) -> None:
        answer = client.get(EXPORT, params={"account_id": ledger.card})
        packet = zipfile.ZipFile(io.BytesIO(answer.content))
        rows = list(
            csv.DictReader(io.StringIO(packet.read("transactions.csv").decode()))
        )
        assert sorted(r["payee"] for r in rows) == ["Gas", "Mystery charge"]


def _chosen(*sections: str, fmt: str = "csv") -> dict[str, object]:
    """The dialog's form as it sends: its ``section_sent`` marker always, so
    nothing ticked reads as nothing rather than as the first open's all."""
    return {"q": "Gas", "format": fmt, "section_sent": "1", "section": list(sections)}


class TestTheDialog:
    @pytest.mark.asyncio
    async def test_it_counts_what_each_section_holds(
        self, hx: TestClient, ledger: Ledger, async_db_session: AsyncSession
    ) -> None:
        gas = await _gas(async_db_session)
        await _with_receipt_and_claim(async_db_session, gas)

        page = hx.get(OPTIONS, params={"q": "Gas"}).text

        counts = {
            row.get("data-export-section"): text(one(row, "[data-count]"))
            for row in dom.select(page, "[data-export-section]")
        }
        assert counts == {"transactions": "1", "receipts": "1", "claims": "1"}
        # First open: everything, as the old one-press zip had it.
        assert len(dom.select(page, "input[name=section][checked]")) == 3

    def test_rows_alone_preview_and_copy_as_the_file_will_read(
        self, hx: TestClient, ledger: Ledger
    ) -> None:
        page = hx.get(OPTIONS, params=_chosen("transactions", fmt="json")).text

        shown = json.loads(text(one(page, "#export-preview [data-preview]")))
        assert [r["payee"] for r in shown] == ["Gas"]
        link = one(page, "#export-preview a[data-export-download]")
        # The whole file, read when pressed: never carried in the dialog.
        copy = one(page, "#export-preview [data-copy-url]")
        assert copy.get("data-copy-url") == link.get("href")
        # A download replaces no page: without it the bar ran for good.
        assert link.get("download") is not None
        assert "format=json" in link.get("href") and "section=transactions" in link.get(
            "href"
        )

    @pytest.mark.asyncio
    async def test_files_make_a_zip_whose_contents_it_lists(
        self, hx: TestClient, ledger: Ledger, async_db_session: AsyncSession
    ) -> None:
        gas = await _gas(async_db_session)
        await _with_receipt_and_claim(async_db_session, gas)

        page = hx.get(OPTIONS, params=_chosen("transactions", "receipts")).text

        listed = [text(f) for f in dom.select(page, "#export-preview [data-file]")]
        assert listed == ["transactions.csv", f"receipts/{gas}-Gas receipt.pdf"]
        none(page, "#export-preview [data-copy-url]")  # a zip is no text to paste

    def test_nothing_ticked_offers_nothing_to_download(
        self, hx: TestClient, ledger: Ledger
    ) -> None:
        none(hx.get(OPTIONS, params=_chosen()).text, "a[data-export-download]")


def test_rows_alone_download_as_one_file(client: TestClient, ledger: Ledger) -> None:
    answer = client.get(
        EXPORT, params={"q": "Gas", "section": "transactions", "format": "json"}
    )

    assert answer.headers["content-type"].startswith("application/json")
    assert 'filename="transactions.json"' in answer.headers["content-disposition"]
    assert [r["payee"] for r in answer.json()] == ["Gas"]


def test_a_payee_a_sheet_would_run_leaves_as_text(
    client: TestClient, ledger: Ledger
) -> None:
    """A bank feed's payee such as ``=HYPERLINK(...)`` reaches the sheet as
    text, as the grids' own CSV copy has it (rows.js); an amount stays a
    number."""
    from app.services.finance.service import table_text

    rows = [{"payee": "=HYPERLINK(1)", "amount": "-20.00"}]
    read = list(
        csv.DictReader(io.StringIO(table_text(["payee", "amount"], rows, "csv")))
    )
    assert read == [{"payee": "'=HYPERLINK(1)", "amount": "-20.00"}]
