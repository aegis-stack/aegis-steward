"""Matter host tools: the case surface Illiana works from.

Each tool opens its own session in production; tests point that at the
transactional test session so seeded rows are visible and rolled back.
"""

from datetime import timedelta

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import registered_tool_names
from app.services.finance.service import FinanceService
from app.services.finance.utils import current_date
from app.services.matters.answers import answer_sheet
from app.services.matters.facts import FactService
from app.services.matters.matters import MatterService
from app.services.matters.models import matter_tag
from app.services.matters.requests import RequestService
from app.services.matters.service import PartyService
import app.services.matters.tools as ai_tools
from tests._session import opens

EXPECTED_TOOLS = {"parties", "matters", "matter", "requests", "facts"}


@pytest.fixture(autouse=True)
def _tools_use_test_session(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ai_tools, "get_async_session", opens(async_db_session))


async def _renewal(db: AsyncSession) -> tuple[int, int]:
    parties = PartyService(db)
    james = await parties.create(name="James Doe", kind="person")
    county = await parties.create(name="Example County DSS", kind="organization")
    matters = MatterService(db)
    matter = await matters.open(
        title="Medicaid renewal",
        kind="medicaid",
        reference="MA-TOOLS-1",
        subject_party_id=james.id,
        counterpart_party_id=county.id,
    )
    request = await RequestService(db).record(
        matter_id=matter.id,
        due_on=current_date() - timedelta(days=6),
        items=[
            {"asked": "A copy of the power of attorney"},
            {"asked": "Proof of GROSS monthly income"},
        ],
    )
    await db.commit()
    return matter.id, request.id


def test_matter_tools_register_on_import() -> None:
    """Importing the module makes every matter tool grantable by name."""
    assert EXPECTED_TOOLS <= set(registered_tool_names())


async def test_matters_reports_the_case_and_what_is_outstanding(
    async_db_session: AsyncSession,
) -> None:
    matter_id, _request = await _renewal(async_db_session)

    rows = (await ai_tools.matters())["matters"]
    case = next(row for row in rows if row["id"] == matter_id)

    assert case["reference"] == "MA-TOOLS-1"
    assert case["subject"] == "James Doe"
    assert case["requests"]["open"] == 1
    # Overdue is read off the clock here too, so the tool and the page
    # cannot disagree about whether a deadline has passed.
    assert case["requests"]["overdue_count"] == 1


async def test_matters_reads_each_cases_note(
    async_db_session: AsyncSession,
) -> None:
    """What she may amend she can read first (#566)."""
    matter = await MatterService(async_db_session).open(
        title="Water heater", note="Plumber coming Thursday"
    )
    await async_db_session.commit()

    rows = (await ai_tools.matters())["matters"]
    case = next(row for row in rows if row["id"] == matter.id)

    assert case["note"] == "Plumber coming Thursday"


async def test_requests_says_what_is_answered_and_what_is_missing(
    async_db_session: AsyncSession,
) -> None:
    matter_id, request_id = await _renewal(async_db_session)
    service = RequestService(async_db_session)
    items = await service.items(request_id)
    await service.attach(items[0].id, 99, "Power of attorney.pdf")
    await async_db_session.commit()

    letter_id = await _on_file(async_db_session, pages=["REQUEST FOR INFORMATION"])
    await service.cite(request_id, letter_id)
    await async_db_session.commit()

    rows = (await ai_tools.requests(matter_id=matter_id, outstanding=False))["requests"]

    assert len(rows) == 1
    assert rows[0]["overdue"] is True
    # The letter behind the asks, by the id `paper` reads.
    assert rows[0]["letter_document_id"] == letter_id
    assert rows[0]["letter"] == "Doe J Request.pdf"
    assert rows[0]["settled"] == 1
    answered = {item["asked"]: item["document_id"] for item in rows[0]["items"]}
    assert answered["A copy of the power of attorney"] == 99
    assert answered["Proof of GROSS monthly income"] is None


async def test_what_is_outstanding_leaves_out_what_is_settled(
    async_db_session: AsyncSession,
) -> None:
    """Asked what was still open, an open letter came with every item it ever
    asked for, and "five open items" was said of two (2026-12-22)."""
    matter_id, request_id = await _renewal(async_db_session)
    service = RequestService(async_db_session)
    first, *rest = await service.items(request_id)
    await service.attach(first.id, 99, "Power of attorney.pdf")
    await async_db_session.commit()

    (row,) = (await ai_tools.requests(matter_id=matter_id))["requests"]

    assert first.asked not in [item["asked"] for item in row["items"]]
    assert len(row["items"]) == len(rest)
    assert row["needed"] == row["total"] - row["settled"] == len(rest)


async def test_alternatives_are_one_open_demand_and_say_so(
    async_db_session: AsyncSession,
) -> None:
    """Any one of a group settles it: three ways to answer one demand were
    three things still to find, on the sheet and to her."""
    matter_id, request_id = await _renewal(async_db_session)
    service = RequestService(async_db_session)
    lead, *rest = await service.items(request_id)
    other = await service.add_item(
        request_id, asked="Or a signed designation", alternative_to=lead.id
    )
    await async_db_session.commit()

    (row,) = (await ai_tools.requests())["requests"]
    groups = {item["id"]: item["option_group"] for item in row["items"]}
    assert row["needed"] == 1 + len(rest)
    assert groups[lead.id] == groups[other.id] is not None
    sheet = await answer_sheet(async_db_session, matter_id)
    assert sheet["outstanding"] == 1 + len(rest)

    await service.mark(other.id, "satisfied")
    sheet = await answer_sheet(async_db_session, matter_id)
    states = {one["item_id"]: one["state"] for one in sheet["answers"]}
    assert sheet["outstanding"] == len(rest)
    assert states[lead.id] == "waived"  # not to be found any more


async def test_a_waived_letter_leaves_nothing_to_find(
    async_db_session: AsyncSession,
) -> None:
    matter_id, request_id = await _renewal(async_db_session)
    await RequestService(async_db_session).waive(request_id)

    assert (await answer_sheet(async_db_session, matter_id))["outstanding"] == 0


@pytest.mark.queryspy(allow_n_plus_one=True)  # by name, then by id: two calls in turn
async def test_one_case_comes_back_whole_by_its_name(
    async_db_session: AsyncSession,
) -> None:
    """ "Tell me about the Medicaid renewal" took two rounds: every case and
    every request to find its id, then its papers and facts by that id.
    One call by name now, and the asks counted as asks: the case row's
    'requests' counts LETTERS, read as "1 of 5 items open" with two open."""
    from app.services.documents.service import DocumentService

    db = async_db_session
    matter_id, request_id = await _renewal(db)
    service = RequestService(db)
    items = await service.items(request_id)
    await service.attach(items[0].id, 99, "Power of attorney.pdf")
    james = next(
        p for p in (await ai_tools.parties())["parties"] if p["name"] == "James Doe"
    )
    await FactService(db).record(
        subject_party_id=james["id"],
        matter_id=matter_id,
        attribute="gross_income",
        label="Pension",
        value_cents=217894,
        period="month",
        provenance="stated",
    )
    letter_id = await _on_file(db, pages=None)
    await DocumentService(db).tag(letter_id, matter_tag(matter_id))
    await db.commit()

    case = await ai_tools.matter("medicaid")
    by_id = await ai_tools.matter(matter_id)

    assert "error" not in case and "error" not in by_id
    assert case["matter"]["id"] == matter_id
    assert case["asks"] == {"open": 1, "total": 2}
    assert [r["id"] for r in case["requests"]] == [request_id]
    assert len(case["requests"][0]["items"]) == 2
    assert [d["id"] for d in case["documents"]] == [letter_id]
    assert [f["label"] for f in case["facts"]] == ["Pension"]
    assert by_id["matter"]["id"] == matter_id


@pytest.mark.queryspy(allow_n_plus_one=True)  # two names asked in turn
async def test_a_case_name_that_matches_none_or_two_says_which_there_are(
    async_db_session: AsyncSession,
) -> None:
    matter_id, _ = await _renewal(async_db_session)
    await MatterService(async_db_session).open(title="Medicaid appeal", kind="medicaid")
    await async_db_session.commit()

    both = await ai_tools.matter("medicaid")
    none = await ai_tools.matter("dental")

    assert "matter" not in both and "matter" not in none
    assert "Medicaid renewal" in both["error"] and "Medicaid appeal" in both["error"]
    assert "Medicaid renewal" in none["error"]


async def test_facts_carry_their_source_and_the_rate_read_as_a_month(
    async_db_session: AsyncSession,
) -> None:
    """A figure without its provenance is not fit for a government form,
    and a daily rate is not a monthly answer until somebody multiplies."""
    matter_id, _request = await _renewal(async_db_session)
    subject = (await ai_tools.parties())["parties"]
    james = next(p for p in subject if p["name"] == "James Doe")
    await FactService(async_db_session).record(
        subject_party_id=james["id"],
        matter_id=matter_id,
        attribute="gross_income",
        label="IBEW pension",
        value_cents=5000,
        period="day",
        provenance="stated",
        source_note="Read off the pension portal",
    )
    await async_db_session.commit()

    rows = (await ai_tools.facts(matter_id=matter_id))["facts"]

    assert rows[0]["value_cents"] == 5000
    assert rows[0]["period"] == "day"
    assert rows[0]["monthly_cents"] == 152188
    assert rows[0]["provenance"] == "stated"
    assert rows[0]["source_note"] == "Read off the pension portal"
    assert rows[0]["verified"] is False


class TestWhoseMoneyThroughIlliana:
    """She can be asked about a parent's account. She is not handed it
    when the question was about ours."""

    @staticmethod
    async def _their_account(db: AsyncSession, name: str) -> tuple[int, int]:
        from app.services.finance.domains.ledger.accounts import create_manual_account
        from app.services.finance.domains.ledger.subjects import (
            assign_subject,
            subject_for_party,
        )

        party = await PartyService(db).create(name=name, kind="person")
        subject = await subject_for_party(db, party.id, name=name)
        await create_manual_account(
            db, name="Ours Checking", account_type="checking", classification="asset"
        )
        theirs = await create_manual_account(
            db, name="Their Pension", account_type="other_asset", classification="asset"
        )
        await assign_subject(db, theirs.id, subject.id)
        await db.commit()
        return party.id, subject.id

    @pytest.mark.asyncio
    @pytest.mark.queryspy(allow_n_plus_one=True)  # three askers, one read each
    async def test_the_default_answer_is_our_money(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import app.services.finance.ai_account_tools as account_tools
        import app.services.finance.tools as finance_tools

        monkeypatch.setattr(finance_tools, "get_async_session", opens(async_db_session))
        monkeypatch.setattr(account_tools, "get_async_session", opens(async_db_session))
        _party_id, subject_id = await self._their_account(
            async_db_session, "Tool Whose One"
        )

        ours = await account_tools.accounts()
        theirs = await account_tools.accounts(whose=str(subject_id))
        everybody = await account_tools.accounts(whose="all")

        assert "Their Pension" not in [a["name"] for a in ours["accounts"]]
        assert [a["name"] for a in theirs["accounts"]] == ["Their Pension"]
        assert "Their Pension" in [a["name"] for a in everybody["accounts"]]

    @pytest.mark.asyncio
    async def test_a_proposal_can_put_an_account_in_someones_name(
        self, async_db_session: AsyncSession
    ) -> None:
        """Working a matter adds change types, not tools: the account is
        proposed like every other write and approved by a person."""
        from app.services.finance.domains.writes.accounts import (
            CreateAccountPayload,
            create_account_describe,
            create_account_execute,
        )

        party = await PartyService(async_db_session).create(
            name="Tool Whose Two", kind="person"
        )
        await async_db_session.commit()
        payload = CreateAccountPayload(
            name="Tool NYSLRS Pension",
            account_type="other_asset",
            whose_party_id=party.id,
        )

        card = await create_account_describe(async_db_session, payload, None)
        result = await create_account_execute(async_db_session, payload, None)
        await async_db_session.commit()

        # The card says whose, because "add an account" and "add an
        # account that is not ours" are different approvals.
        assert any("Tool Whose Two" in row.value for row in card)
        assert result["whose"] == "Tool Whose Two"
        ours, _ = await FinanceService(async_db_session).list_accounts()
        assert "Tool NYSLRS Pension" not in [a.name for a in ours]

    @pytest.mark.asyncio
    async def test_the_account_reports_its_links(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Asked what it knew about a pension, she answered "nothing
        linked" while the account itself named a subject, an institution
        and a member id - none of which the tool reported."""

        import app.services.finance.ai_account_tools as account_tools
        from app.services.finance.domains.ledger.accounts import create_manual_account
        from app.services.finance.domains.ledger.subjects import (
            assign_subject,
            institution_for_party,
            subject_for_party,
        )

        monkeypatch.setattr(account_tools, "get_async_session", opens(async_db_session))
        parties = PartyService(async_db_session)
        person = await parties.create(name="Linked Subject", kind="person")
        fund = await parties.create(name="Linked Pension Fund", kind="organization")
        subject = await subject_for_party(async_db_session, person.id, name=person.name)
        bank = await institution_for_party(async_db_session, fund.id, name=fund.name)
        account = await create_manual_account(
            async_db_session,
            name="Linked Pension",
            account_type="other_asset",
            classification="asset",
            institution_id=bank.id,
        )
        account.reference = "R10932601"
        await assign_subject(async_db_session, account.id, subject.id)
        await async_db_session.commit()

        [row] = [
            a
            for a in (await account_tools.accounts(whose=str(subject.id)))["accounts"]
            if a["name"] == "Linked Pension"
        ]

        assert row["whose"] == "Linked Subject"
        assert row["held_with"] == "Linked Pension Fund"
        assert row["reference"] == "R10932601"


async def _on_file(db: AsyncSession, *, pages: list[str] | None) -> int:
    """A stored document, with its pages already read or not read at all."""
    from app.services.documents.models import DocumentPage
    from app.services.documents.service import DocumentService

    document = await DocumentService(db).ingest(
        b"%PDF-1.4 not really",
        title="Doe J Request.pdf",
        media_type="application/pdf",
    )
    for number, text in enumerate(pages or [], start=1):
        db.add(
            DocumentPage(
                document_id=document.id,
                page_number=number,
                status="read",
                method="text",
                text=text,
            )
        )
    await db.commit()
    return int(document.id or 0)


async def test_paper_returns_a_read_document_without_reading_it_again(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    async def never(document_id: int, **kwargs: object) -> str:
        calls.append(document_id)
        return "job"

    monkeypatch.setattr(ai_tools, "start_extraction", never)
    document_id = await _on_file(
        async_db_session, pages=["REQUEST FOR INFORMATION", "Provide proof of income"]
    )

    found = await ai_tools.paper(document_id)
    assert "error" not in found

    assert found["read"] is True
    assert found["title"] == "Doe J Request.pdf"
    assert "--- page 1 ---" in found["text"] and "--- page 2 ---" in found["text"]
    assert "Provide proof of income" in found["text"]
    assert calls == []  # already read: no second pass


async def test_paper_waits_for_the_worker_and_returns_the_text(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the worker, not inline - but the call sits on the job, so the
    person asking gets the letter in the same turn."""
    from app.services.documents.models import DocumentPage

    queued: list[int] = []

    async def enqueue(document_id: int, **kwargs: object) -> str:
        queued.append(document_id)
        return "job-1"

    async def lands(job_id: str, **kwargs: object) -> str:
        async_db_session.add(
            DocumentPage(
                document_id=queued[0],
                page_number=1,
                status="read",
                method="vision",
                text="Due 9/8/2026",
            )
        )
        await async_db_session.commit()
        return "done"

    monkeypatch.setattr(ai_tools, "start_extraction", enqueue)
    monkeypatch.setattr(ai_tools, "wait_for_extraction", lands)
    document_id = await _on_file(async_db_session, pages=None)

    found = await ai_tools.paper(document_id)
    assert "error" not in found

    assert queued == [document_id]
    assert found["read"] is True
    assert found["reading"] is None
    assert "Due 9/8/2026" in found["text"]


async def test_paper_says_so_when_the_read_outlasts_the_wait(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def enqueue(document_id: int, **kwargs: object) -> str:
        return "job-1"

    async def still_going(job_id: str, **kwargs: object) -> str:
        return "running"

    monkeypatch.setattr(ai_tools, "start_extraction", enqueue)
    monkeypatch.setattr(ai_tools, "wait_for_extraction", still_going)
    document_id = await _on_file(async_db_session, pages=None)

    found = await ai_tools.paper(document_id)
    assert "error" not in found

    assert found["read"] is False
    assert found["reading"] == "job-1"


async def test_paper_names_a_missing_document() -> None:
    assert "error" in await ai_tools.paper(999_999)


async def test_parties_hand_back_their_paper(async_db_session: AsyncSession) -> None:
    """A place's statements are readable with paper(): the ids ride on
    the party, so "what has NYSLRS sent us" is one call, not a hunt."""
    from app.services.documents.service import DocumentService
    from app.services.matters.models import party_tag

    place = await PartyService(async_db_session).create(
        name="NYSLRS", kind="organization", owner_user_id=None
    )
    documents = DocumentService(async_db_session)
    statement = await documents.ingest(
        b"%PDF-1.4 statement",
        title="NYSLRS statement.pdf",
        media_type="application/pdf",
    )
    await documents.tag(statement.id, party_tag(place.id))
    await async_db_session.commit()

    found = next(
        p for p in (await ai_tools.parties())["parties"] if p["id"] == place.id
    )

    assert found["document_ids"] == [statement.id]


async def test_a_matters_documents_are_listed_by_the_matter_not_by_their_names(
    async_db_session: AsyncSession,
) -> None:
    """Asked how the 2025 tax forms looked, she listed the whole shelf and
    kept titles from IMG_6612 to IMG_6618 - dropping IMG_6611, the
    Citizens 1099-INT. A matter's paper is found by the matter (#433)."""
    from app.services.documents.service import DocumentService

    db = async_db_session
    matter_id, _ = await _renewal(db)
    documents = DocumentService(db)
    on_it = []
    for title in ("IMG_6611.jpeg", "IMG_6612.jpeg"):
        filed = await documents.ingest(
            title.encode(), title=title, media_type="image/jpeg"
        )
        await documents.tag(int(filed.id or 0), matter_tag(matter_id))
        on_it.append(int(filed.id or 0))
    await documents.ingest(b"elsewhere", title="IMG_6613.jpeg", media_type="image/jpeg")
    await db.commit()

    listed = await ai_tools.documents(matter_id=matter_id)
    case = next(
        m for m in (await ai_tools.matters())["matters"] if m["id"] == matter_id
    )

    assert sorted(d["id"] for d in listed["documents"]) == sorted(on_it)
    assert case["documents"] == 2


async def test_a_contacts_documents_are_listed_by_the_contact(
    async_db_session: AsyncSession,
) -> None:
    """Asked what the school sent, she has the school's contact; its paper
    is found by it, never by guessing titles."""
    from app.services.documents.service import DocumentService
    from app.services.matters.models import party_tag

    db = async_db_session
    school = await PartyService(db).create(name="Example School", kind="organization")
    documents = DocumentService(db)
    theirs = await documents.ingest(
        b"trot", title="Turkey Trot", media_type="text/plain"
    )
    await documents.tag(int(theirs.id or 0), party_tag(int(school.id or 0)))
    await documents.ingest(b"other", title="Electric bill", media_type="text/plain")
    await db.commit()

    listed = await ai_tools.documents(party_id=int(school.id or 0))

    assert [d["id"] for d in listed["documents"]] == [theirs.id]


async def test_the_shelf_counts_every_match_by_kind(
    async_db_session: AsyncSession,
) -> None:
    """Asked what paperwork there is, she printed all 406 documents, then
    asked eight more times, one kind a run, to count them. The shelf counts
    every match by kind, past the page."""
    from app.services.documents.domains.shelf import SHELF_PAGE
    from app.services.documents.service import DocumentService

    documents = DocumentService(async_db_session)
    for n in range(SHELF_PAGE):
        await documents.ingest(f"l{n}".encode(), title=f"Letter {n}", kind="letter")
    await documents.ingest(b"t", title="1099-INT, 2025", kind="tax")
    await async_db_session.commit()

    shelf = await ai_tools.documents()

    assert shelf["by_kind"] == {"letter": SHELF_PAGE, "tax": 1}
    assert len(shelf["documents"]) == SHELF_PAGE


async def test_a_cases_paper_is_listed_whole(async_db_session: AsyncSession) -> None:
    """Past the page, a statement on the case read as one nobody has."""
    from app.services.documents.domains.shelf import SHELF_PAGE
    from app.services.documents.service import DocumentService

    documents = DocumentService(async_db_session)
    case = await MatterService(async_db_session).open(title="Renewal", kind="medicaid")
    for n in range(SHELF_PAGE + 1):
        paper = await documents.ingest(f"s{n}".encode(), title=f"Statement {n}")
        await documents.tag(paper.id, matter_tag(case.id))
    await async_db_session.commit()

    shelf = await ai_tools.documents(matter_id=case.id)

    assert len(shelf["documents"]) == SHELF_PAGE + 1


async def test_a_documents_figures_come_back_with_it(
    async_db_session: AsyncSession,
) -> None:
    """How much was the 1099-NEC? On the document, not in a reading that
    may have aged out (#442)."""
    from app.services.documents.service import DocumentService

    db = async_db_session
    documents = DocumentService(db)
    form = await documents.ingest(
        b"1099-NEC", title="Pure Proactive Health 1099-NEC, 2025"
    )
    await documents.add_figures(
        int(form.id or 0), {"box 1 nonemployee compensation": "$86,380.00"}
    )
    from app.services.documents.models import DocumentPage

    db.add(
        DocumentPage(
            document_id=int(form.id or 0),
            page_number=1,
            status="read",
            method="text",
            text="NONEMPLOYEE COMPENSATION 1 86380.00",
        )
    )
    await db.commit()

    (listed,) = (await ai_tools.documents(q="1099-NEC"))["documents"]
    read = await ai_tools.paper(int(form.id or 0))
    assert "error" not in read

    expected = {"box 1 nonemployee compensation": "$86,380.00"}
    assert listed["figures"] == expected
    assert read["figures"] == expected
