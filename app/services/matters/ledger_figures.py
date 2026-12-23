"""What the register says, for an ask that wants a figure we have not proved.

The county asked for the balance as of 1 August 2026. The register held
762 imported transactions summing to $3,137.44 and no statement covered
that date, so the answer sheet said "nothing filed against this yet"
while the app plainly knew a number (2026-09-18).

Both halves of that are wrong to hide. The number is worth seeing - it
is what the answer will be, near enough to plan around - and the gap
between what the register BELIEVES and what a statement PROVES is worth
seeing more, because it is the thing somebody has to go and close before
the form can be sent. So: offered, never counted. An item with only this
against it stays missing.

Nothing is guessed. The ask has to NAME an attribute this can answer and
a date to answer it ON; a running total with no date on it is not an
answer to anything a county asked.
"""

from __future__ import annotations

from datetime import timedelta
from math import ceil
import re
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.utils import current_date
from app.services.matters.facts import in_words
from app.services.matters.models import RequestItem
from app.services.matters.queries import asks_beside
from app.services.matters.requests import needed
from app.services.matters.schemas import (
    AskedItem,
    Attachable,
    FactRow,
    RequestRow,
    ShelfRow,
    TheirAccount,
)

# What the register can speak to. A balance and a resource value are the
# same question asked by two agencies; income is NOT here, because a
# month's deposits are not a wage and an app that offered them as one
# would be inventing a figure somebody then writes on a form.
FROM_THE_REGISTER = ("account_balance", "resource_value")


async def unproven_figures(
    db: AsyncSession, matter_id: int, item: Any
) -> list[dict[str, Any]]:
    """What the register says about this ask, per account, as of its date.

    Empty unless the ask names an attribute the register can speak to
    AND the date it is asked as of. Empty, too, when the matter names no
    subject: whose accounts these are is the whole question, and every
    account in the app is not an answer to it.
    """
    from app.services.finance.service import ledger_queries as queries
    from app.services.finance.service import register_balance_as_of

    if item.ask not in FROM_THE_REGISTER or item.as_of is None:
        return []

    offers = []
    for account in await _accounts_of(db, matter_id):
        # An account whose register holds nothing has nothing to say,
        # and a "$0.00, unverified" line beside an ask is worse than
        # silence: it reads as an answer somebody checked.
        if not await queries.has_nonreconcile_register(db, account.id):
            continue
        offers.append(
            {
                "account_id": account.id,
                "account": account.name,
                "value_cents": await register_balance_as_of(db, account.id, item.as_of),
                "as_of": item.as_of,
                # Said outright rather than left to a colour: this sheet
                # is printed and read beside a form in black and white.
                "proven": False,
            }
        )
    return offers


async def _accounts_of(db: AsyncSession, matter_id: int) -> list[Any]:
    """The accounts held in the name of whoever the case is about; none
    where it names nobody.

    Both halves are already written: ``subject_of`` is the read-only
    party-to-subject lookup (a page that looks at a contact must not make
    them a subject by looking), and ``accounts_page`` is the one query
    that knows what "whose accounts" means - including that a hidden or
    deleted row is not one.
    """
    from app.services.finance.service import ledger_queries as queries
    from app.services.finance.service import subject_of
    from app.services.matters.matters import MatterService

    matter = await MatterService(db).get(matter_id)
    if matter is None or matter.subject_party_id is None:
        return []
    subject = await subject_of(db, matter.subject_party_id)
    if subject is None:
        return []
    accounts, _total = await queries.accounts_page(
        db,
        owner_user_id=None,
        include_hidden=False,
        page=1,
        page_size=200,
        subject_id=subject.id,
    )
    return [account for account in accounts if not account.is_closed]


def _statements(filed: list[ShelfRow]) -> dict[int, list[ShelfRow]]:
    """The statements among ``filed``, by the account each is of."""
    held: dict[int, list[ShelfRow]] = {}
    for paper in filed:
        for on in paper["accounts"] if paper["kind"] == "statement" else []:
            held.setdefault(on["account_id"], []).append(paper)
    return held


# "last 60 days", "past 3 months"; an ask that dates itself any other way is
# not read here, so never said to be found.
_PERIOD = re.compile(r"\b(?:last|past) (\d+) (day|month)s?\b")
# An account's statements, never a signed one from a landlord or an employer;
# a closed account's are not among the ones we track.
_OF_ACCOUNTS = re.compile(
    r"^(?!.*\bclosed\b).*(?:\b(?:bank|checking|savings|brokerage|credit union|account)"
    r" statement|\bstatements?\b.*\baccounts?\b)",
    re.DOTALL,
)
_DATED = re.compile(r"\d|\b(?:last|past|since|week|month|quarter|year)")


def mark_found(
    asked: list[RequestRow], filed: list[ShelfRow], accounts: list[TheirAccount]
) -> None:
    """Name on each open item for statements the ones on the case that answer
    it (``found``): read as still needed, it was said to be missing with the
    papers listed under it (2026-12-23)."""
    # In words too: given the ids alone she went on asking whether "every
    # account" had been covered.
    covers = "On file, only to attach: for every open account of theirs on the books "
    covers += f"({', '.join(account['account'] for account in accounts)})"
    for item in _open(asked):
        if papers := _covering(item, filed, accounts):
            item["found"] = papers
            item["on_file"] = covers


def _open(asked: list[RequestRow]) -> list[AskedItem]:
    """The items nothing settles yet, on any letter (``requests.needed``)."""
    left = {
        item.id
        for one in asked
        for item in needed([RequestItem(**dict[str, Any](i)) for i in one["items"]])
    }
    return [item for one in asked for item in one["items"] if item["id"] in left]


def mark_known(asked: list[RequestRow], facts: list[FactRow]) -> None:
    """Say on each open ask for income what we know of theirs (``known``)
    and what that is worth to it: a deposit is net, and where gross is wanted
    it does not answer. Left to her, one question was answered yes, no and
    that she could not say (2026-12-23). One of the right kind is offered,
    never said to be the one they mean: two asks for gross income were a
    pension's and Social Security's (``answers._figure``)."""
    said: dict[str, list[str]] = {"gross_income": [], "net_income": []}
    for fact in facts:
        if fact["attribute"] in said:
            words = ", ".join(in_words(dict(fact)))
            dated = f", as of {fact['as_of']}" if fact["as_of"] else ""
            said[fact["attribute"]].append(f"{fact['subject']}: {words}{dated}")
    for item in _open(asked):
        if item["ask"] not in said:
            continue
        if known := "; ".join(said[item["ask"]]):
            item["known"] = (
                f"{known}. That is the kind of figure this ask wants: check it "
                "is the one they mean."
            )
        elif item["ask"] == "gross_income" and (net := "; ".join(said["net_income"])):
            item["known"] = (
                f"{net}. It does not answer this ask: that is net, what is left "
                "once anything is taken out, and they want gross. The payer's own "
                "letter or stub would say it."
            )


def _covering(
    item: AskedItem, filed: list[ShelfRow], accounts: list[TheirAccount]
) -> list[int]:
    """The statements that cover ``item`` for every account of theirs: one
    a month of the days it names, any one where it names none."""
    text = item["asked"].casefold()
    named = _PERIOD.search(text)
    if not _OF_ACCOUNTS.search(text) or item["as_of"]:
        return []
    if not named and _DATED.search(text):
        return []
    days = int(named[1]) * (30 if named[2] == "month" else 1) if named else 0
    first = (current_date() - timedelta(days=days)).isoformat() if days else ""
    held = _statements(filed)
    found: dict[int, None] = {}
    for account in accounts:
        inside = [
            paper
            for paper in held.get(account["account_id"], [])
            if (paper["document_date"] or "") >= first
        ]
        if len({paper["document_date"] for paper in inside}) < max(1, ceil(days / 30)):
            return []
        found.update(dict.fromkeys(paper["id"] for paper in inside))
    return list(found)


async def attachments(
    db: AsyncSession, matter_id: int, asked: list[RequestRow]
) -> list[Attachable]:
    """The proposal for each paper ``found``; one with no line that says what
    it covers is left for a person to cite. Handed over whole: worked out by
    her script, attaching two statements took from 7 seconds to 50
    (2026-12-23)."""
    wanted = [
        (item["id"], paper)
        for one in asked
        for item in one["items"]
        for paper in item.get("found", [])
    ]
    cited = await _periods(db, matter_id) if wanted else {}
    return [
        {"document_id": paper, "request_item_id": item}
        for item, paper in wanted
        if paper in cited
    ]


async def _periods(db: AsyncSession, matter_id: int) -> dict[int, tuple[int, str]]:
    """The page and line on which each of a case's statements says the days
    it covers."""
    from app.services.documents.service import pages_tagged
    from app.services.matters.service import matter_tag

    cited: dict[int, tuple[int, str]] = {}
    for page in await pages_tagged(db, matter_tag(matter_id), "statement"):
        for line in (page.text or "").splitlines():
            if "period" in line.casefold():
                cited.setdefault(page.document_id, (page.page_number, line.strip()))
    return cited


async def cite(
    db: AsyncSession, payloads: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """``payloads`` for ``document.evidence_link``, each statement for an ask
    for statements that came without its page or its line given both; any
    other is refused as it stands, as its line is what a person judges it by.
    Copying them she dropped the line one time and the page the next
    (2026-12-23)."""
    ids = ("document_id", "request_item_id")
    short = [
        p
        for p in payloads
        if not (p.get("page") and p.get("because"))
        and all(isinstance(p.get(key), int) for key in ids)
    ]
    if not short:
        return payloads
    # A batch is of one case; one of another is refused as it stands.
    matter_id, asked = await asks_beside(db, short[0]["request_item_id"])
    cited = await _periods(db, matter_id) if matter_id else {}
    whole = []
    for payload in payloads:
        wording = asked.get(payload["request_item_id"], "") if payload in short else ""
        if _OF_ACCOUNTS.search(wording.casefold()):
            if line := cited.get(payload["document_id"]):
                payload = {**payload, "page": line[0], "because": line[1]}
        whole.append(payload)
    return whole


async def their_accounts(
    db: AsyncSession, matter_id: int, filed: list[ShelfRow]
) -> list[TheirAccount]:
    """The accounts of whoever the case is about, each with the statements
    of it among ``filed``, the case's paper."""
    statements = _statements(filed)
    return [
        {
            "account_id": account.id,
            "account": account.name,
            "statements": [one["title"] for one in statements.get(account.id, [])],
        }
        for account in await _accounts_of(db, matter_id)
    ]
