"""Facts: what you can say about the subject, and how you know.

A page of its own because a fact outlives the case that gathered it -
what James's pension paid in August is true whether or not the renewal
that asked is still open - and because the provenance is half the row:
every control here exists to make the source as easy to record as the
number.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.responses import Response

from app.components.web_frontend.confirming import confirm_dialog
from app.components.web_frontend.filters import parse_date
from app.components.web_frontend.nav import section
from app.components.web_frontend.rendering import (
    dialog,
    dialog_done,
    or_404,
    where_from,
)
from app.core.db import get_async_session
from app.services.finance.deps import get_owner_user_id
from app.services.matters.deps import get_matter_service
from app.services.matters.facts import FactService, drawn, one_line, place_book
from app.services.matters.matters import MatterService
from app.services.matters.service import (
    FACT_ATTRIBUTES,
    FACT_PERIODS,
    FACT_PROVENANCE,
    PartyService,
    party_or_new,
)
from app.services.matters.words import word

SECTION = section("matters")
router = APIRouter(prefix=SECTION.path)

FACT = "/facts/{fact_id:int}"


def _cents(amount: str) -> int | None:
    """Dollars as typed to cents; an empty box is no figure at all.

    ``money_to_cents`` is the one parser - it already takes the dollar
    sign and the commas people paste off a statement, and reads blank as
    zero, which here means "they did not give a number" rather than
    "they gave zero".
    """
    from app.components.web_frontend.filters import money_to_cents

    if not (amount or "").strip():
        return None
    cents = money_to_cents(amount)
    if cents is None:
        raise ValueError(f"{amount!r} is not an amount.")
    return cents


async def _subjects(
    matters: MatterService, matter_id: int | None
) -> list[dict[str, Any]]:
    """Who a fact on this matter can be about: everyone in the case,
    then everybody else. A fact is about a PERSON - it is their money -
    so the case's own people lead."""
    inside = (
        [party.id for _, party in await matters.participants(matter_id)]
        if matter_id
        else []
    )
    parties = await PartyService(matters.db).find()
    ranked = sorted(parties, key=lambda p: (p.id not in inside, p.sort_name or p.name))
    return [{"id": p.id, "name": p.name} for p in ranked]


async def facts_for(db: AsyncSession, matter_id: int) -> list[dict[str, Any]]:
    """The facts gathered for this case, as the page draws them."""
    places = await place_book(db)
    return [
        drawn(fact, places) for fact in await FactService(db).find(matter_id=matter_id)
    ]


async def _form(
    request: Request,
    matters: MatterService,
    matter_id: int | None,
    status_code: int = 200,
    errors: list[str] | None = None,
    account_id: int | None = None,
    **typed: Any,
) -> Response:
    from app.services.documents.service import DocumentService
    from app.services.matters.service import matter_tag

    filed, _ = (
        await DocumentService(matters.db).list_documents(tag=matter_tag(matter_id))
        if matter_id
        else ([], 0)
    )
    book = await place_book(matters.db)
    return dialog(
        request,
        "partials/matters/fact.html",
        status_code,
        matter_id=matter_id,
        account_id=account_id,
        post=(
            f"{SECTION.path}/{matter_id}/facts/new"
            if matter_id
            else f"/accounts/{account_id}/facts/new"
        ),
        path=SECTION.path,
        subjects=await _subjects(matters, matter_id),
        attributes=FACT_ATTRIBUTES,
        periods=FACT_PERIODS,
        provenances=FACT_PROVENANCE,
        documents=[{"id": d.id, "name": d.title} for d in filed],
        places=[
            {"id": party_id, "name": place["name"]}
            for party_id, place in book.items()
            if place["website"]
        ],
        errors=errors or [],
        typed=typed,
    )


@router.get("/{matter_id:int}/facts/new", include_in_schema=False)
async def new_fact(
    request: Request,
    matter_id: int,
    matters: MatterService = Depends(get_matter_service),
) -> Response:
    or_404(await matters.get(matter_id))
    return await _form(request, matters, matter_id)


class FactForm(BaseModel):
    """The dialog as posted: one claim, with where it came from."""

    subject_party_id: str = ""
    new_subject: str = ""
    attribute: str = "gross_income"
    label: str = ""
    amount: str = ""
    period: str = "month"
    text_value: str = ""
    as_of: str = ""
    provenance: str = "stated"
    document_id: str = ""
    source_party_id: str = ""
    new_place: str = ""
    page: str = ""
    source_note: str = ""
    source_url: str = ""
    verified: str = ""


async def _record(
    request: Request,
    matters: MatterService,
    form: FactForm,
    owner_user_id: int | None,
    *,
    matter_id: int | None,
    account_id: int | None = None,
    back: str,
) -> Response:
    """``form`` recorded and the page at ``back`` shown, or the dialog
    again with what is wrong."""
    db = matters.db
    try:
        whose = await party_or_new(
            db, form.subject_party_id, form.new_subject, owner_user_id=owner_user_id
        )
        if not whose:
            raise ValueError("Say who the fact is about.")
        await FactService(db).record(
            subject_party_id=whose,
            matter_id=matter_id,
            account_id=account_id,
            attribute=form.attribute,
            label=form.label,
            value_cents=_cents(form.amount),
            period=form.period,
            text_value=form.text_value,
            as_of=parse_date(form.as_of),
            provenance=form.provenance,
            document_id=int(form.document_id) if form.document_id else None,
            source_party_id=await party_or_new(
                db,
                form.source_party_id,
                form.new_place,
                kind="organization",
                owner_user_id=owner_user_id,
            ),
            page=int(form.page) if form.page else None,
            source_note=form.source_note,
            source_url=form.source_url,
            verified=bool(form.verified),
            owner_user_id=owner_user_id,
        )
    except ValueError as exc:
        typed = form.model_dump(exclude={"new_subject", "new_place", "verified"})
        return await _form(
            request, matters, matter_id, 422, [str(exc)], account_id, **typed
        )
    await db.commit()
    return dialog_done(back, "Recorded")


@router.post("/{matter_id:int}/facts/new", include_in_schema=False)
async def record_fact(
    request: Request,
    matter_id: int,
    form: Annotated[FactForm, Form()],
    owner_user_id: int | None = Depends(get_owner_user_id),
    matters: MatterService = Depends(get_matter_service),
) -> Response:
    """One claim, with where it came from."""
    or_404(await matters.get(matter_id))
    back = f"{SECTION.path}/{matter_id}/facts"
    return await _record(
        request, matters, form, owner_user_id, matter_id=matter_id, back=back
    )


@router.post(FACT + "/verify", include_in_schema=False)
async def verify(request: Request, fact_id: int) -> Response:
    """Somebody checked it against the source. Never set by extraction:
    the whole point of the flag is that a person looked."""
    async with get_async_session() as db:
        facts = FactService(db)
        fact = await facts.get(fact_id)
        or_404(fact)
        await facts.verify(fact_id, not fact.verified)
        await db.commit()
        matter_id = fact.matter_id
    return dialog_done(
        where_from(request, f"{SECTION.path}/{matter_id or ''}"),
        "Verified" if not fact.verified else "Unverified",
    )


@router.get(FACT + "/forget", include_in_schema=False)
async def forget_confirm(request: Request, fact_id: int) -> Response:
    """Ask first. There is no undo, and the row beside it looks identical
    when the duplicate is what you came to remove."""
    async with get_async_session() as db:
        fact = or_404(await FactService(db).get(fact_id))
        said = one_line(fact)
    return confirm_dialog(
        request,
        title=f"Remove this {word('fact')}?",
        body=said,
        url=f"{SECTION.path}/facts/{fact_id}/forget",
        method="post",
    )


@router.post(FACT + "/forget", include_in_schema=False)
async def forget(request: Request, fact_id: int) -> Response:
    """A fact recorded by mistake. A WRONG fact is superseded instead -
    this is for the row that should never have existed."""
    async with get_async_session() as db:
        facts = FactService(db)
        fact = await facts.get(fact_id)
        or_404(fact)
        matter_id = fact.matter_id
        await facts.forget(fact_id)
        await db.commit()
    return dialog_done(
        where_from(request, f"{SECTION.path}/{matter_id or ''}"), "Forgotten"
    )


# The same dialog, opened from an account. A figure read off a pension
# portal is a fact about that account, and walking to the matter to
# record it is how it does not get recorded.
accounts = APIRouter(prefix="/accounts")


async def _account_subject(
    matters: MatterService, account_id: int
) -> tuple[int, int | None]:
    """The party whose account this is, and the open case they are the
    subject of - so a figure recorded here lands where it is asked for."""
    from app.services.finance.service import FinanceAccount, FinanceSubject

    account = await matters.db.get(FinanceAccount, account_id)
    if account is None or not account.subject_id:
        raise HTTPException(status_code=404)
    subject = await matters.db.get(FinanceSubject, account.subject_id)
    if subject is None or not subject.party_id:
        raise HTTPException(status_code=404)
    for matter in await matters.find(status="open"):
        for link, party in await matters.participants(matter.id):
            if party.id == subject.party_id and link.role == "subject":
                return subject.party_id, matter.id
    return subject.party_id, None


@accounts.get("/{account_id:int}/facts/new", include_in_schema=False)
async def new_account_fact(
    request: Request,
    account_id: int,
    matters: MatterService = Depends(get_matter_service),
) -> Response:
    party_id, matter_id = await _account_subject(matters, account_id)
    return await _form(
        request,
        matters,
        matter_id,
        account_id=account_id,
        subject_party_id=str(party_id),
    )


@accounts.post("/{account_id:int}/facts/new", include_in_schema=False)
async def record_account_fact(
    request: Request,
    account_id: int,
    form: Annotated[FactForm, Form()],
    owner_user_id: int | None = Depends(get_owner_user_id),
    matters: MatterService = Depends(get_matter_service),
) -> Response:
    """A fact recorded from the account it is about."""
    _party_id, matter_id = await _account_subject(matters, account_id)
    return await _record(
        request,
        matters,
        form,
        owner_user_id,
        matter_id=matter_id,
        account_id=account_id,
        back=f"/accounts/{account_id}/overview",
    )
