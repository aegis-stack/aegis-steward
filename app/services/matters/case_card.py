"""A case, drawn under an answer (the ``case`` card kind): what was asked,
what is in, what is still to find and by when, the paper on file and what
is known about their money.

She names the case, never its rows: a renewal charted as bars of 1 and 0
said nothing a list does not say better (2026-12-22). The server reads it
as ``matter`` does and stages it as the case page does (``drawing.steps``),
and hands it back to her to answer from: one call for what is left,
whether the paper is there, and whose it is."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel

from app.services.ai.service import cards
from app.services.documents.models import kind_label
from app.services.matters import tools
from app.services.matters.drawing import steps
from app.services.matters.facts import in_words
from app.services.matters.models import RequestItem
from app.services.matters.schemas import Attachable, TheirAccount


class CaseAsk(BaseModel):
    """What she asks for: the case, by words of its title or its id."""

    case: str | int


class CaseStep(BaseModel):
    """One demand of a letter; its alternatives are one step."""

    key: str = ""  # the demand, whichever option speaks for it
    item_id: int  # what an ``ask.attach`` proposal takes
    asked: str
    settled: bool
    status: str  # an item's: satisfied, not_applicable, waived, needed
    paper: str | None = None  # the document that answers it
    # What it asks for is on the case, not yet attached: what that covers.
    on_file: str | None = None
    known: str | None = None  # an income ask's: what we know, and if it answers


class CasePaper(BaseModel):
    """A document on the case, and whose account a statement is of."""

    document_id: int
    title: str
    kind: str  # as the pages say it
    whose: str | None  # "James Doe", "Ours"; None on no account


class CaseFigure(BaseModel):
    """What is known about their money, and how."""

    label: str
    said: str  # "$1,483.00 a month"
    as_of: str | None
    source: str
    checked: bool  # against the source, by a person


class CaseCard(BaseModel):
    """What is kept: the case as it stood when it was last drawn."""

    title: str
    matter_id: int
    reference: str | None
    subject: str | None  # whose case it is
    counterpart: str | None  # who is asking
    due_on: date | None
    overdue: bool
    settled: int
    total: int
    steps: list[CaseStep]
    papers: list[CasePaper]
    accounts: list[TheirAccount]  # "every account" of a demand is these
    figures: list[CaseFigure]
    attach: list[Attachable] = []  # what attaches what is ``on_file``


async def prepare(ask: CaseAsk) -> CaseCard:
    """``ask`` read as it stands; ValueError naming the cases there are when
    it is none of them, or more than one."""
    found: Any = await tools.matter(ask.case)
    if "error" in found:
        raise ValueError(found["error"])
    matter, letters = found["matter"], found["requests"]
    # What still stands; a case with nothing open shows what it was.
    asked = [one for one in letters if one["status"] == "open"] or letters
    papers = {row["id"]: row for row in found["documents"]}
    due = [one["due_on"] for one in asked if one["due_on"]]
    return CaseCard(
        title=matter["title"],
        matter_id=matter["id"],
        reference=matter["reference"],
        subject=matter["subject"],
        counterpart=matter["counterpart"],
        due_on=min(due, default=None),
        overdue=any(one["overdue"] for one in asked),
        settled=sum(one["settled"] for one in asked),
        total=sum(one["total"] for one in asked),
        steps=[
            _step(step, one)
            for one in asked
            for step in steps([RequestItem(**item) for item in one["items"]], papers)
        ],
        papers=[_paper(row) for row in papers.values()],
        accounts=found["accounts"],
        figures=[_figure(fact) for fact in found["facts"]],
        attach=found["attach"],
    )


def _step(step: dict[str, Any], letter: dict[str, Any]) -> CaseStep:
    """A page's step: the option that settled it speaks for it."""
    items = {item["id"]: item for item in letter["items"]}
    options = [items[one["id"]] for one in step["options"]]
    told = step["told"]
    paper = told["document"]
    return CaseStep(
        key=f"{letter['id']}:{step['id']}",
        item_id=told["id"],
        asked=told["asked"],
        settled=step["settled"],
        status=told["status"],
        paper=paper["title"] if paper else None,
        on_file=next((s for one in options if (s := one.get("on_file"))), None),
        known=next((s for one in options if (s := one.get("known"))), None),
    )


def _paper(row: dict[str, Any]) -> CasePaper:
    whose = {on["whose"] or "Ours" for on in row["accounts"]}
    return CasePaper(
        document_id=row["id"],
        title=row["title"],
        kind=kind_label(SimpleNamespace(**row)),
        whose=" and ".join(sorted(whose)) or None,
    )


def _figure(fact: dict[str, Any]) -> CaseFigure:
    label, said = in_words(fact)
    return CaseFigure(
        label=label,
        said=said,
        as_of=fact["as_of"],
        source=fact["source_note"] or fact["provenance"],
        checked=fact["verified"],
    )


def _the_one_asked(answer: Any) -> dict[str, Any] | None:
    """The case ``requests`` came back with, where every ask is of one."""
    cases = {one["matter_id"] for one in (answer or {}).get("requests", [])}
    return {"case": cases.pop()} if len(cases) == 1 else None


cards.register_kind(
    "case",
    CaseAsk,
    rows=0,
    stored=CaseCard,
    prepare=prepare,
    again=lambda card: {"case": card.matter_id},
    lookup=cards.Lookup(
        "matter",
        "This case is drawn on its card, in place of any you drew of it: what "
        "is in, what is still needed, the paper on file and their accounts. An "
        "item with 'on_file' is not missing: say what it says, and ask for no more; "
        "'attach' is its payloads for propose_many. One with 'known' is "
        "answered from it: say whether what we know is what they want. "
        "Answer from what you read, now and when they ask more of this case, "
        "and draw nothing else of it.",
        also={"requests": _the_one_asked},
    ),
)
