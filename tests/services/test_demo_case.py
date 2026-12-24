"""The demo's Medicaid case (#658), left where its take starts: the
shape is ``demo_seed.case``'s docstring."""

from datetime import timedelta
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.change_queue import PendingChange
from app.services.documents.service import Document, DocumentPage, DocumentTag
from app.services.finance.constants import account_tag
from app.services.finance.domains.ledger.net_worth_rule import counts_in_net_worth
from app.services.finance.models import FinanceAccount, FinanceTransaction
from app.services.finance.seeds import demo_seed
from app.services.finance.utils import current_date
from app.services.matters.service import (
    Fact,
    Matter,
    MatterParticipant,
    Party,
    Request,
    RequestItem,
    matter_tag,
)

OWNER = 1


async def _all(db: AsyncSession, model: type) -> list[Any]:
    return list((await db.exec(select(model))).all())


async def _his(db: AsyncSession) -> FinanceAccount:
    return (
        await db.exec(
            select(FinanceAccount).where(FinanceAccount.name == demo_seed.CASE_ACCOUNT)
        )
    ).one()


async def _live_parties(db: AsyncSession) -> list[Party]:
    return [p for p in await _all(db, Party) if p.deleted_at is None]


async def _seeded(db: AsyncSession) -> None:
    await demo_seed.seed_demo(db, owner_user_id=OWNER)
    await db.commit()


@pytest.mark.usefixtures("files")
class TestTheCase:
    @pytest.mark.asyncio
    async def test_the_matter_is_about_james_and_with_the_county_once(
        self, async_db_session: AsyncSession
    ) -> None:
        await _seeded(async_db_session)

        [matter] = await _all(async_db_session, Matter)
        names = {p.id: (p.kind, p.name) for p in await _all(async_db_session, Party)}
        assert sorted(names.values()) == [
            ("organization", "Example County DSS"),
            ("person", "James Doe"),
        ]
        assert (matter.title, matter.kind, matter.cadence) == (
            "Medicaid renewal",
            "medicaid",
            "annual",
        )
        assert names[matter.subject_party_id] == ("person", "James Doe")
        assert names[matter.counterpart_party_id][1] == "Example County DSS"
        roles = {
            (m.role, m.party_id)
            for m in await _all(async_db_session, MatterParticipant)
        }
        assert roles == {
            ("subject", matter.subject_party_id),
            ("agency", matter.counterpart_party_id),
        }

    @pytest.mark.asyncio
    async def test_the_request_is_never_overdue_on_the_day_it_is_seeded(
        self, async_db_session: AsyncSession
    ) -> None:
        await _seeded(async_db_session)

        [request] = await _all(async_db_session, Request)
        today = current_date()
        assert request.received_on == today - timedelta(days=21)
        assert request.due_on == today + timedelta(days=9)
        assert request.status == "open"

    @pytest.mark.asyncio
    async def test_five_asks_as_the_county_wrote_them_three_settled(
        self, async_db_session: AsyncSession
    ) -> None:
        await _seeded(async_db_session)

        items = sorted(
            await _all(async_db_session, RequestItem), key=lambda i: i.ordinal
        )
        assert [(i.asked, i.status) for i in items] == [
            ("Signed renewal form", "satisfied"),
            ("Proof of address", "satisfied"),
            ("Current life insurance policy", "not_applicable"),
            ("Proof of income for the last 30 days", "needed"),
            ("Bank statements for every account, last 60 days", "needed"),
        ]

    @pytest.mark.asyncio
    async def test_his_account_is_his_and_out_of_the_household_net_worth(
        self, async_db_session: AsyncSession
    ) -> None:
        await _seeded(async_db_session)

        his = await _his(async_db_session)
        assert his.subject_id is not None
        assert not counts_in_net_worth(his)
        rows = (
            await async_db_session.exec(
                select(FinanceTransaction).where(
                    FinanceTransaction.account_id == his.id
                )
            )
        ).all()
        # Three months back: a Social Security deposit in each, and bills.
        deposits = [r for r in rows if r.amount == demo_seed.SOCIAL_SECURITY]
        assert len(deposits) == 3
        assert any(r.amount < 0 for r in rows)
        assert min(r.date_ for r in rows) >= current_date() - timedelta(days=90)

    @pytest.mark.asyncio
    async def test_the_letter_is_on_the_request_and_the_statements_on_the_account(
        self, async_db_session: AsyncSession
    ) -> None:
        await _seeded(async_db_session)

        [matter] = await _all(async_db_session, Matter)
        [request] = await _all(async_db_session, Request)
        his = await _his(async_db_session)
        papers = {d.id: d for d in await _all(async_db_session, Document)}
        tags: dict[int, set[str]] = {}
        for tag in await _all(async_db_session, DocumentTag):
            tags.setdefault(tag.document_id, set()).add(tag.label)
        letter = papers[request.document_id]
        assert letter.kind == "letter"
        statements = [d for d in papers.values() if d.kind == "statement"]
        assert len(statements) == 2
        for paper in (letter, *statements):
            assert matter_tag(int(matter.id)) in tags[paper.id]
        for statement in statements:
            assert account_tag(int(his.id)) in tags[statement.id]
        # No benefit letter: proof of income has nothing to answer it.
        assert len(papers) == 3
        # Read already: nothing waits on extraction or a model.
        pages = await _all(async_db_session, DocumentPage)
        assert {p.document_id for p in pages if p.status == "read" and p.text} == set(
            papers
        )

    @pytest.mark.asyncio
    async def test_only_the_payments_nobody_can_place_want_a_category(
        self, async_db_session: AsyncSession
    ) -> None:
        """Asked what was uncategorized, she listed the mortgage and the
        water bill: the newest month's bills had none (2026-12-23)."""
        from app.services.finance.seeds.demo_household import _UNCATEGORIZED
        from app.services.finance.service import FinanceService

        await _seeded(async_db_session)

        bare, _ = await FinanceService(async_db_session).uncategorized_transactions(
            owner_user_id=OWNER, limit=None
        )
        assert bare
        assert {t.name for t in bare} <= {name for _, _, name, _ in _UNCATEGORIZED}

    @pytest.mark.asyncio
    async def test_his_income_is_said_from_the_deposits(
        self, async_db_session: AsyncSession
    ) -> None:
        await _seeded(async_db_session)

        [fact] = await _all(async_db_session, Fact)
        assert (fact.provenance, fact.period, fact.value_cents) == (
            "ledger",
            "month",
            demo_seed.SOCIAL_SECURITY,
        )

    @pytest.mark.asyncio
    async def test_no_card_answers_an_ask_before_the_take(
        self, async_db_session: AsyncSession
    ) -> None:
        """The nightly join reads what arrived in the last three days."""
        from app.services.documents.domains.reading.joins import join_recent_arrivals

        await _seeded(async_db_session)
        await join_recent_arrivals(async_db_session, owner_user_id=OWNER)

        changes = await _all(async_db_session, PendingChange)
        assert not [
            c
            for c in changes
            if c.change_type in ("document.evidence_link", "ask.amend")
        ]


@pytest.mark.usefixtures("files")
class TestClearingTheCase:
    @pytest.mark.asyncio
    async def test_reset_rebuilds_one_case_and_leaves_a_users_own(
        self, async_db_session: AsyncSession
    ) -> None:
        from app.services.matters.service import MatterService

        mine = await MatterService(async_db_session).open(
            title="Medicaid renewal", kind="medicaid", owner_user_id=OWNER
        )
        await _seeded(async_db_session)

        await demo_seed.seed_demo(async_db_session, owner_user_id=OWNER, reset=True)
        await async_db_session.commit()

        matters = await _all(async_db_session, Matter)
        assert len(matters) == 2
        assert mine.id in {m.id for m in matters}
        assert len(await _all(async_db_session, Request)) == 1
        assert len(await _live_parties(async_db_session)) == 2

    @pytest.mark.asyncio
    async def test_clear_takes_the_whole_case(
        self, async_db_session: AsyncSession
    ) -> None:
        await _seeded(async_db_session)

        await demo_seed.clear_demo(async_db_session, owner_user_id=OWNER)
        await async_db_session.commit()

        for model in (
            Matter,
            Request,
            RequestItem,
            Fact,
            MatterParticipant,
            Document,
            DocumentTag,
            DocumentPage,
            FinanceAccount,
        ):
            assert await _all(async_db_session, model) == [], model.__name__
        assert await _live_parties(async_db_session) == []
