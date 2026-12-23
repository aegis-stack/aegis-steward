"""The demo's Medicaid case: James Doe, his checking account, the county's
letter and what it asked for, his statements, and the one figure the
ledger can say about him.

Fictional throughout. Dates hang off the seed day, so the request is
never overdue on the day the demo is recorded. Built for one take that
crosses from the money into the case: two asks are answered, one does
not apply, and two are open - the statements are on file to answer one,
and nothing answers proof of income, because there is no benefit letter
(on purpose).

Matters have no marker column, so the marked account carries the ids of
everything else (``metadata["case"]``): clearing reaches the case
through the account, and can never reach a matter a user made.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.money import format_money
from app.core.pdf import pdf_bytes
from app.services.documents.service import DocumentService
from app.services.finance.constants import account_tag
from app.services.finance.models import FinanceAccount
from app.services.finance.seeds.demo_plan import _month_starts
from app.services.finance.seeds.demo_seed.shared import (
    DEMO_MARKER_KEY,
    DEMO_MARKER_VALUE,
)
from app.services.finance.service import FinanceService, subject_for_party
from app.services.matters.service import (
    FactService,
    MatterService,
    PartyService,
    RequestService,
    matter_tag,
    party_tag,
)

CASE_ACCOUNT = "James Doe Checking"
REFERENCE = "MA-DEMO-0001"
SOCIAL_SECURITY = 148_300
_OPENING = 212_000
# (day of the month, payee, cents, category): the bills a month brings.
_BILLS = (
    (8, "Lakeside Electric", -7_840, "RENT_AND_UTILITIES"),
    (12, "County Water", -4_215, "RENT_AND_UTILITIES"),
    (15, "Maple Street Pharmacy", -2_340, "MEDICAL"),
    (20, "Prairie Phone", -3_500, "RENT_AND_UTILITIES"),
)
_DEPOSIT = (3, "SSA TREAS 310 SOC SEC", SOCIAL_SECURITY, "INCOME")
_FILED = {name: category for _, name, _, category in (_DEPOSIT, *_BILLS)}
# Confirmed with the household's, as the family who pays them would.
CASE_BILLS = tuple(name for _, name, _, _ in _BILLS)
# The letter's asks, as the county wrote them: (asked, ask, settled as).
_ASKS = (
    ("Signed renewal form", None, "satisfied"),
    ("Proof of address", None, "satisfied"),
    ("Current life insurance policy", None, "not_applicable"),
    ("Proof of income for the last 30 days", "gross_income", None),
    ("Bank statements for every account, last 60 days", "account_balance", None),
)


def _ledger(anchor: date) -> list[tuple[date, str, int]]:
    """Three months of James's checking, oldest first."""
    start = anchor - timedelta(days=90)
    rows = [
        (month.replace(day=day), name, cents)
        for month in _month_starts(anchor, 4)
        for day, name, cents, _ in (_DEPOSIT, *_BILLS)
    ]
    return sorted(r for r in rows if start <= r[0] < anchor)


def _statement(
    rows: list[tuple[date, str, int]], opening: int, first: date, last: date
) -> tuple[str, int]:
    """A month's statement page, and the balance it closes on."""
    balance = opening
    lines = [
        "Lakeshore Community Bank (fictional, for the demo)",
        f"{CASE_ACCOUNT} - monthly statement",
        f"Statement period: {first:%B %-d, %Y} to {last:%B %-d, %Y}",
        "",
        f"Opening balance: {format_money(opening)}",
    ]
    for when, name, cents in rows:
        if first <= when <= last:
            balance += cents
            lines.append(f"{when:%m/%d}  {name}  {format_money(cents)}")
    lines += [f"Closing balance: {format_money(balance)}"]
    return "\n".join(lines), balance


def _letter(received: date, due: date) -> str:
    return "\n".join(
        [
            "Example County Department of Social Services (fictional)",
            "Medicaid Unit",
            f"{received:%B %-d, %Y}",
            "",
            "James Doe",
            f"Case number: {REFERENCE}",
            "",
            "Re: Your annual Medicaid renewal",
            "",
            f"To continue your coverage, send us the following by {due:%B %-d, %Y}:",
            *(f"{n}. {asked}" for n, (asked, _, _) in enumerate(_ASKS, start=1)),
            "",
            "This letter is part of a demonstration and refers to no real person.",
        ]
    )


async def _file(
    db: AsyncSession,
    text: str,
    *,
    title: str,
    kind: str,
    dated: date,
    tags: list[str],
    owner_user_id: int | None,
) -> int:
    """One paper, already read, and its id; nothing waits on extraction.
    Bytes already on file are somebody's paper, not the demo's, and
    clearing would take them: refused."""
    documents = DocumentService(db)
    document, created = await documents.store_read(
        pdf_bytes([text]),
        text,
        method="text_layer",
        title=title,
        kind=kind,
        media_type="application/pdf",
        owner_user_id=owner_user_id,
        document_date=dated,
    )
    if not created:
        raise ValueError(f"{title!r} is already on file.")
    for tag in tags:
        await documents.tag(int(document.id or 0), tag)
    return int(document.id or 0)


async def seed_case(
    service: FinanceService, *, owner_user_id: int | None, anchor: date
) -> tuple[FinanceAccount, int]:
    """Write the case and James's account; the account and how many
    transactions it holds. Writes; the caller commits."""
    db = service.db
    parties = PartyService(db)
    james = await parties.create(
        name="James Doe", kind="person", owner_user_id=owner_user_id
    )
    county = await parties.create(
        name="Example County DSS", kind="organization", owner_user_id=owner_user_id
    )
    james_id, county_id = int(james.id or 0), int(county.id or 0)

    rows = _ledger(anchor)
    account = await service.create_manual_account(
        owner_user_id=owner_user_id,
        name=CASE_ACCOUNT,
        account_type="checking",
        classification="asset",
        current_balance=_OPENING + sum(cents for _, _, cents in rows),
    )
    account_id = int(account.id or 0)
    # His money, not the household's: out of its net worth.
    subject = await subject_for_party(
        db, james_id, name=james.name, owner_user_id=owner_user_id
    )
    # On the row, not ``assign_subject``: its net-worth redraw is the
    # seed's own recompute at the end.
    account.subject_id = subject.id
    for when, name, cents in rows:
        category = await service.get_or_create_pfc_category(_FILED[name])
        await service.create_transaction(
            owner_user_id=owner_user_id,
            account_id=account_id,
            amount=cents,
            txn_date=when,
            name=name,
            original_description=name,
            category_id=category.id,
            category_source="rule",
            flush=False,
        )

    received, due = anchor - timedelta(days=21), anchor + timedelta(days=9)
    matters = MatterService(db)
    matter = await matters.open(
        title="Medicaid renewal",
        kind="medicaid",
        reference=REFERENCE,
        subject_party_id=james_id,
        counterpart_party_id=county_id,
        owner_user_id=owner_user_id,
        opened_on=received,
    )
    matter_id = int(matter.id or 0)
    filed = matter_tag(matter_id)
    letter = await _file(
        db,
        _letter(received, due),
        title="Medicaid renewal: information needed",
        kind="letter",
        dated=received,
        tags=[filed, party_tag(county_id)],
        owner_user_id=owner_user_id,
    )
    requests = RequestService(db)
    request = await requests.record(
        matter_id=matter_id,
        items=[{"asked": asked, "ask": ask} for asked, ask, _ in _ASKS],
        document_id=letter,
        requester_party_id=county_id,
        received_on=received,
        due_on=due,
        owner_user_id=owner_user_id,
    )
    for item, (_, _, settled) in zip(
        await requests.items(int(request.id or 0)), _ASKS, strict=True
    ):
        if settled:
            await requests.mark(int(item.id or 0), settled)
    await matters.set_cadence(
        matter_id, cadence="annual", next_expected_on=received + timedelta(days=365)
    )

    # The last 60 days, as two monthly statements filed on the account
    # and the case.
    balance = _OPENING + sum(c for when, _, c in rows if when < anchor - timedelta(60))
    statements: list[int] = []
    for first in (anchor - timedelta(days=60), anchor - timedelta(days=30)):
        last = first + timedelta(days=29)
        text, balance = _statement(rows, balance, first, last)
        statements.append(
            await _file(
                db,
                text,
                title=f"{CASE_ACCOUNT} statement, {first:%b %-d} to {last:%b %-d}",
                kind="statement",
                dated=last,
                tags=[filed, account_tag(account_id)],
                owner_user_id=owner_user_id,
            )
        )

    deposits = [when for when, _, cents in rows if cents == SOCIAL_SECURITY]
    await FactService(db).record(
        subject_party_id=james_id,
        attribute="net_income",
        account_id=account_id,
        value_cents=SOCIAL_SECURITY,
        period="month",
        label="Social Security, as deposited",
        as_of=deposits[-1],
        provenance="ledger",
        source_note=f"The monthly deposit into {CASE_ACCOUNT}",
        matter_id=matter_id,
        owner_user_id=owner_user_id,
    )

    account.metadata_ = {
        DEMO_MARKER_KEY: DEMO_MARKER_VALUE,
        "case": {
            "matter_id": matter_id,
            "party_ids": [james_id, county_id],
            "document_ids": [letter, *statements],
        },
    }
    db.add(account)
    await db.flush()
    return account, len(rows)
