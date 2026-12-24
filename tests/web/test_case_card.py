"""A case card (``case_card``): a case drawn as a checklist, not as bars
of 1 and 0. She names the case; the server reads it, keeps it as it stood
and hands it back to her to answer from."""

from collections.abc import Iterator
from datetime import timedelta
import inspect
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel import select as query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend.rendering import fragment
from app.core.tools import result_data
from app.services.ai.domains.chat import cards
from app.services.ai.domains.chat.cards import card_stage, draw_card
from app.services.ai.domains.chat.chat_kit.run_code_guard import with_lookup_drawn
from app.services.ai.domains.chat.user_memory import memory_user
from app.services.change_queue import propose_many
from app.services.documents.models import Document, DocumentPage, DocumentTag
from app.services.finance.constants import account_tag
from app.services.finance.domains.detection.analyst.prompts import FINANCE_ASKS
from app.services.finance.models import FinanceAccount
from app.services.finance.service import FinanceService, subject_for_party
from app.services.finance.utils import current_date
from app.services.matters import case_card, tools
from app.services.matters.case_card import CaseAsk
from app.services.matters.models import Fact, RequestItem
from app.services.matters.service import (
    FactService,
    MatterService,
    PartyService,
    RequestService,
    matter_tag,
)
from tests._session import opens
from tests.services.ai._script import script_result
from tests.web.cards import CARDS, opened, stored
from tests.web.dom import none, one, select, text
from tests.web.overseer import AI, sign_in, status_with

CLUB = "Doe Christmas Club"


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    sign_in(app, monkeypatch, status_with(services=[AI]))
    return TestClient(app)


@pytest.fixture
async def renewal(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncSession:
    """A parent's renewal: one ask answered, one settled by either of two
    papers, one open, with a statement of the parent's own account."""
    db = async_db_session
    monkeypatch.setattr(tools, "get_async_session", opens(db))
    james = await PartyService(db).create(name="James Doe", kind="person")
    subject = await subject_for_party(db, james.id, name="James Doe")
    held = [
        await FinanceService(db).create_manual_account(
            owner_user_id=None,
            name=name,
            account_type="checking",
            classification="asset",
            current_balance=0,
        )
        for name in ("Doe Checking", "Doe Savings", CLUB)
    ]
    for account in held:
        account.subject_id = subject.id
    matter = await MatterService(db).open(
        title="Medicaid renewal", kind="medicaid", subject_party_id=james.id
    )
    statement = Document(
        title="November statement", kind="statement", storage_key="s", content_hash="s"
    )
    db.add(statement)
    await db.flush()
    # One statement of two of the three.
    on = [account_tag(account.id) for account in held[:2]]
    for label in (matter_tag(matter.id), *on):
        db.add(DocumentTag(document_id=statement.id, label=label))
    letters = RequestService(db)
    letter = await letters.record(
        matter_id=matter.id,
        due_on=current_date() + timedelta(days=9),
        items=[
            {"asked": "Signed form"},
            {"asked": "A lease"},
            {"asked": "A utility bill"},
            {"asked": "Bank statements, last 60 days"},
            {"asked": "A burial policy"},
        ],
    )
    form, lease, bill, _, burial = await letters.items(letter.id)
    lease.option_group = bill.option_group = "home"
    await letters.mark(form.id, "satisfied")
    await letters.mark(burial.id, "not_applicable")
    await letters.mark(bill.id, "satisfied")
    await FactService(db).record(
        subject_party_id=james.id,
        matter_id=matter.id,
        attribute="net_income",
        label="Social Security",
        value_cents=148_300,
        period="month",
        provenance="ledger",
    )
    await db.flush()
    return db


@pytest.fixture
def drawing(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> Iterator[list[dict[str, Any]]]:
    """A turn whose cards are kept beside the case."""
    monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))
    with memory_user("0", conversation_id="conv-1"), card_stage() as staged:
        yield staged


@pytest.mark.usefixtures("renewal", "drawing")
async def test_one_call_draws_it_and_answers_from_it() -> None:
    """What is left, whether the paper is there and whose it is, and what
    comes in: each was its own search, and the parent's statement was said
    to be missing for our own accounts (2026-12-22)."""
    case = result_data(await draw_card("case", {"case": "medicaid"}))["card"]

    assert (case["settled"], case["total"], case["overdue"]) == (3, 4, False)
    assert [(s["asked"], s["settled"]) for s in case["steps"]] == [
        ("Signed form", True),
        ("A utility bill", True),  # the alternative that answered
        ("Bank statements, last 60 days", False),
        ("A burial policy", True),
    ]
    assert case["papers"][0]["whose"] == "James Doe"
    assert {a["account"]: a["statements"] for a in case["accounts"]} == {
        "Doe Checking": ["November statement"],
        "Doe Savings": ["November statement"],
        "Doe Christmas Club": [],
    }
    assert case["figures"][0]["said"] == "$1,483.00 a month"


@pytest.mark.usefixtures("renewal")
async def test_a_case_nobody_has_names_the_ones_there_are(
    drawing: list[dict[str, Any]],
) -> None:
    refused = result_data(await draw_card("case", {"case": "passport"}))

    assert "Medicaid renewal" in refused["error"] and drawing == []


@pytest.mark.usefixtures("renewal")
async def test_it_is_drawn_as_a_checklist(client: TestClient) -> None:
    card = await case_card.prepare(CaseAsk(case="medicaid"))
    html = opened(client, await stored("case", card))

    assert text(one(html, "[data-standing]")) == "3 of 4 done"
    marks = [mark.get("data-node") for mark in select(html, "[data-node]")]
    assert marks == ["done", "done", "open", "not-asked"]
    assert "Still needed" in text(select(html, "[data-step]")[2])
    assert "James Doe" in text(one(html, "[data-paper]"))
    assert "1 statement" in text(one(html, "[data-accounts]"))
    assert "No statement" in text(one(html, "[data-accounts]"))
    assert "$1,483.00 a month" in text(one(html, "[data-figures]"))
    none(html, "canvas")


async def _filed(
    db: AsyncSession, *days_ago: int | None, asked: str | None = None
) -> str:
    """How the statements' step reads with one of every account of theirs
    filed for each of ``days_ago`` (None: undated), ``asked`` in its place."""
    first = (await db.exec(query(Document))).one()
    club = (
        await db.exec(query(FinanceAccount).where(FinanceAccount.name == CLUB))
    ).one()
    db.add(DocumentTag(document_id=first.id, label=account_tag(club.id)))
    await db.flush()
    labels = (
        await db.exec(
            query(DocumentTag.label).where(DocumentTag.document_id == first.id)
        )
    ).all()
    papers = [first]
    for n in range(1, len(days_ago)):
        papers.append(
            Document(
                title=f"Statement {n}",
                kind="statement",
                storage_key=f"s{n}",
                content_hash=f"s{n}",
            )
        )
        db.add(papers[-1])
        await db.flush()
        for label in labels:
            db.add(DocumentTag(document_id=papers[-1].id, label=label))
    for paper, days in zip(papers, days_ago, strict=True):
        if days is not None:
            paper.document_date = current_date() - timedelta(days=days)
    if asked:
        (await db.exec(query(RequestItem))).all()[3].asked = asked
    await db.flush()
    return html_of(await case_card.prepare(CaseAsk(case="medicaid")))


def html_of(card: case_card.CaseCard) -> str:
    drawn = fragment(
        "partials/chat/cards/case.html",
        card=card.model_dump(),
        card_id="c",
        card_url="",
        large=True,
    )
    return text(select(drawn, "[data-step]")[2])


@pytest.mark.queryspy(allow_n_plus_one=True)  # the case, drawn and read
async def test_what_she_reads_names_the_papers_found(
    renewal: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """She said the statements were still needed beside a card that had them:
    what she reads and what the card draws are the one read."""
    read: list[Any] = []
    whole = tools.matter

    async def kept(case: int | str) -> Any:
        read.append(await whole(case))
        return read[-1]

    monkeypatch.setattr(tools, "matter", kept)
    for number, said in ((1, "Doe Bank"), (2, "Statement period: a month\nMore")):
        renewal.add(DocumentPage(document_id=1, page_number=number, text=said))

    assert "Found, ready to attach" in await _filed(renewal, 1, 31)
    attach = [{"document_id": 1, "request_item_id": 4}]
    assert read[0]["attach"] == attach
    card = await case_card.prepare(CaseAsk(case="medicaid"))
    assert [dict(one) for one in card.attach] == attach
    # Filed with the line it cites. She copied it and dropped the line one
    # time, the page the next, and was refused (2026-12-23).
    line = {"page": 2, "because": "Statement period: a month"}
    link = "document.evidence_link"
    [filed] = await propose_many(renewal, link, attach, owner_user_id=None)
    assert filed.payload == attach[0] | line
    [own] = await propose_many(
        renewal, link, [attach[0] | {"page": 1, "because": "hers"}], owner_user_id=None
    )
    assert own.payload["because"] == "hers"
    # No line of its own; days covered are no proof of anything else; no id.
    for wrong in ({"document_id": 2}, {"request_item_id": 1}, {"document_id": [1]}):
        with pytest.raises(ValueError, match="page"):
            await propose_many(renewal, link, [attach[0] | wrong], owner_user_id=None)
    items = read[0]["requests"][0]["items"]
    assert [len(item.get("found", [])) for item in items] == [0, 0, 0, 2, 0]
    assert "every open account of theirs" in items[3]["on_file"]
    assert CLUB in items[3]["on_file"]


@pytest.mark.queryspy(allow_n_plus_one=True)  # the case, before and after
@pytest.mark.parametrize(
    ("ask", "attribute", "said"),
    [
        ("gross_income", "net_income", "It does not answer this ask"),
        ("gross_income", "gross_income", "check it is the one they mean"),
        ("net_income", "net_income", "check it is the one they mean"),
        ("net_income", "gross_income", None),
        ("account_balance", "net_income", None),
    ],
)
async def test_an_income_ask_says_whether_what_we_know_answers_it(
    renewal: AsyncSession, ask: str, attribute: str, said: str | None
) -> None:
    """Asked whether the deposits cover the income part, she said yes, no,
    and that she did not know the program's limit (2026-12-23)."""
    (await renewal.exec(query(RequestItem))).all()[3].ask = ask
    (await renewal.exec(query(Fact))).one().attribute = attribute
    await renewal.flush()

    card = await case_card.prepare(CaseAsk(case="medicaid"))

    known = [step.known for step in card.steps]
    assert known[0] is known[1] is known[3] is None  # settled
    if said is None:
        assert known[2] is None
    else:
        assert said in known[2]
        assert "James Doe: Social Security, $1,483.00 a month" in known[2]
    # Settled by its alternative, it is asked no more of.
    items = (await renewal.exec(query(RequestItem))).all()
    items[3].option_group = "home"
    items[1].ask = ask
    await renewal.flush()
    again = await case_card.prepare(CaseAsk(case="medicaid"))
    assert not any(step.known for step in again.steps)


@pytest.mark.parametrize(
    ("days_ago", "asked", "reads"),
    [
        ((20,), None, "Still needed"),  # a month of the sixty days
        ((20, 20), None, "Still needed"),  # the same month twice
        ((90, 120), None, "Still needed"),  # older than they asked for
        ((1, 31, 62), "Account statements for the past 3 months", "Found"),
        ((1,), "Account statements for the past 3 months", "Still needed"),
        ((400,), "Account statements since January", "Still needed"),  # not read here
        ((None,), "Bank statements", "Found"),  # no days named
        ((None,), "A signed statement from the landlord", "Still needed"),
        ((None,), "Bank statements for any closed account", "Still needed"),
    ],
)
async def test_found_is_only_what_covers_the_days_asked_for(
    renewal: AsyncSession, days_ago: tuple[int | None, ...], asked: str, reads: str
) -> None:
    assert reads in await _filed(renewal, *days_ago, asked=asked)


@pytest.mark.queryspy(allow_n_plus_one=True)  # the case, before and after
@pytest.mark.usefixtures("renewal")
@pytest.mark.parametrize("size", ["", "large"])
async def test_a_card_up_is_drawn_again_as_things_stand(
    client: TestClient, async_db_session: AsyncSession, size: str
) -> None:
    """A paper approved beside the card: the card says so without her
    drawing another, and still does when the thread is opened again."""
    card_id = await stored("case", await case_card.prepare(CaseAsk(case="medicaid")))
    client.headers["HX-Request"] = "true"
    shown = client.get(f"{CARDS}/{card_id}?size={size}").text
    again = one(shown, "[data-redraws]")
    assert again.get("hx-trigger") == "change:resolved from:body"
    ask = (await async_db_session.exec(query(RequestItem))).all()[3]
    await RequestService(async_db_session).mark(ask.id, "satisfied")

    redrawn = client.post(str(again.get("hx-post"))).text

    # Taken from the reply by what is in it, or the card up is emptied.
    assert one(redrawn, str(again.get("hx-select")))
    assert again.get("hx-target") == "closest [data-card]"
    assert again.get("hx-sync") == "this:replace"

    assert text(one(redrawn, "[data-standing]")) == "4 of 4 done"
    # It moves from what it said: the bar slides, the one new tick lands.
    assert one(redrawn, "progress").get("style") == "--was: 75.0%"
    assert len(select(redrawn, "[data-lands]")) == 1
    assert text(one(opened(client, card_id), "[data-standing]")) == "4 of 4 done"


@pytest.mark.usefixtures("renewal")
async def test_the_one_case_with_open_asks_is_drawn(
    drawing: list[dict[str, Any]],
) -> None:
    """Asked what they are forgetting, she read the open asks and never the
    case: nothing was drawn until it was asked for by name (2026-12-23)."""
    asked = await tools.requests()

    result = await with_lookup_drawn(script_result("requests", asked))

    assert "drawn on its card" in result.return_value["drawn"]
    # She never read the case: told only that it was drawn, she sent them to
    # our own banks for statements that were on file (2026-12-23).
    shown = result.return_value["card"]
    assert {a["account"] for a in shown["accounts"]} == {
        "Doe Checking",
        "Doe Savings",
        CLUB,
    }
    assert [card["kind"] for card in drawing] == ["chat_card"]


def test_what_they_are_forgetting_is_all_one_script() -> None:
    """Asked it with a payment still unplaced, she wrote a script of her own
    that read the payment and the bills, and told them "nothing much" with a
    renewal due in a week (2026-12-24): hers now reads all three."""
    [ask] = [a for a in FINANCE_ASKS if "forgetting" in a.said]
    for tool in ("requests", "projection", "cleanup_candidates", "matter"):
        assert f"await {tool}(" in ask.script


@pytest.mark.usefixtures("renewal")
async def test_asks_of_no_one_case_draw_none(drawing: list[dict[str, Any]]) -> None:
    two = {"requests": [{"matter_id": 1}, {"matter_id": 2}]}
    for asked in ({"requests": []}, two):
        result = await with_lookup_drawn(script_result("requests", asked))
        assert "drawn" not in result.return_value
    assert drawing == []


def test_a_case_a_script_looked_up_is_drawn_as_its_card() -> None:
    """She read the case and drew a table of it (2026-12-23): what the
    lookup was asked is what the card takes."""
    lookup = dict(cards.lookups())["case"]
    asked = inspect.signature(tools.matter).parameters

    assert lookup.tool == tools.matter.__name__
    assert lookup.payload({"case": "medicaid"}) == {"case": "medicaid"}
    assert set(CaseAsk.model_fields) == set(asked)
