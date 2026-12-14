"""A receipt is attached to its transaction, from the register (#331).

The row's menu opens a dialog that takes a PDF or a photo; it lands on
the shelf like any upload (``documents.file_upload``), filed on the
transaction by ``transaction_tag``, and the row comes back wearing the
paperclip that opens it. Its own module because ``transactions`` is at
its budget.
"""

from __future__ import annotations

from mimetypes import guess_type
from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from starlette.responses import Response

from app.components.web_frontend.documents import file_upload
from app.components.web_frontend.rendering import close_dialog, dialog, with_toast
from app.components.web_frontend.routes.finance.register import (
    RegisterFilters,
    listing_for,
    register_filters,
)
from app.components.web_frontend.routes.finance.transactions import (
    _txns,
    rows_response,
)
from app.components.web_frontend.routes.requests import ACCEPTS
from app.services.finance.constants import transaction_tag
from app.services.finance.deps import get_finance_service, get_owner_user_id
from app.services.finance.service import (
    FORMATS,
    SECTIONS,
    FinanceService,
    Format,
    Packet,
    packet_bytes,
    read_packet,
    table_text,
)

router = APIRouter(prefix="/transactions")

# How many rows leave in one packet: a year of a busy household, not a
# page. ponytail: one zip in memory; stream it if a packet ever outgrows this.
PACKET_ROWS = 5000


# How many rows the dialog's preview shows: enough to see the shape.
PREVIEW_ROWS = 5
Sections = Annotated[list[str] | None, Query(alias="section")]


def _chosen(section: list[str] | None, section_sent: str) -> set[str]:
    """The dialog's ticks; nothing ticked is nothing (``section_sent``, the
    form's marker), and no word at all (a first open) is everything."""
    if not section and not section_sent:
        return set(SECTIONS)
    return set(section or ()) & set(SECTIONS)


async def _packet(
    filters: Annotated[RegisterFilters, Depends(register_filters)],
    service: Annotated[FinanceService, Depends(get_finance_service)],
    owner_user_id: Annotated[int | None, Depends(get_owner_user_id)],
    account_id: int | None = None,
) -> Packet:
    """The register's filtered rows, read for export: the listing the page shows."""
    listing = await listing_for(
        filters, account_id, service, owner_user_id, page_size=PACKET_ROWS
    )
    return await read_packet(service.db, listing.items, owner_user_id=owner_user_id)


@router.get("/export", include_in_schema=False)
async def export_packet(
    packet: Annotated[Packet, Depends(_packet)],
    section: Sections = None,
    section_sent: str = "",
    format: Format = "csv",
) -> Response:
    """The chosen sections of the register's rows (#332): the rows alone
    as one file, with receipts or claims as one zip."""
    name, body = await packet_bytes(packet, _chosen(section, section_sent), format)
    return Response(
        body,
        media_type=guess_type(name)[0],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/export/options", include_in_schema=False)
async def export_options(
    request: Request,
    packet: Annotated[Packet, Depends(_packet)],
    filters: Annotated[RegisterFilters, Depends(register_filters)],
    section: Sections = None,
    section_sent: str = "",
    account_id: int | None = None,
    format: Format = "csv",
) -> Response:
    """What an export will hold, before it is taken: each section with its
    count, the format, what the download holds and a look at its rows."""
    chosen = _chosen(section, section_sent)
    counts = packet.counts()
    first = next(iter(packet.tables(chosen).values()), None)
    picked = [key for key in SECTIONS if key in chosen]
    download = "/transactions/export?" + filters.query(
        account_id=account_id, format=format, section=picked
    )
    return dialog(
        request,
        "partials/transactions/export.html",
        url=request.url.path,
        scope=parse_qsl(filters.query(account_id=account_id)),
        sections=[(key, label, counts[key]) for key, label in SECTIONS.items()],
        formats=FORMATS,
        chosen=chosen,
        format=format,
        contents=list(packet.layout(chosen, format)),
        preview=table_text(first[0], first[1][:PREVIEW_ROWS], format) if first else "",
        more=max(0, len(first[1]) - PREVIEW_ROWS) if first else 0,
        download=download,
        copy_url=download if Packet.single(chosen) else None,
    )


def _form(
    request: Request,
    transaction_id: int,
    show_account: bool,
    errors: list[str] | None = None,
) -> Response:
    return dialog(
        request,
        "partials/transactions/receipt.html",
        422 if errors else 200,
        post=f"/transactions/{transaction_id}/receipt",
        accepts=ACCEPTS,
        show_account=show_account,
        errors=errors or [],
    )


@router.get("/{transaction_id:int}/receipt", include_in_schema=False)
async def receipt_form(
    request: Request,
    transaction_id: int,
    show_account: bool = False,
    service: FinanceService = Depends(get_finance_service),
    owner_user_id: int | None = Depends(get_owner_user_id),
) -> Response:
    await _txns(service, [transaction_id], owner_user_id)
    return _form(request, transaction_id, show_account)


@router.post("/{transaction_id:int}/receipt", include_in_schema=False)
async def attach_receipt(
    request: Request,
    transaction_id: int,
    file: Annotated[UploadFile | None, File()] = None,
    show_account: Annotated[bool, Form()] = False,
    service: FinanceService = Depends(get_finance_service),
    owner_user_id: int | None = Depends(get_owner_user_id),
) -> Response:
    """File the receipt on its transaction; the row comes back with it."""
    txns = await _txns(service, [transaction_id], owner_user_id)
    try:
        document = await file_upload(
            service.db,
            file,
            owner_user_id=owner_user_id,
            tags=(transaction_tag(transaction_id),),
            kind="receipt",
        )
    except HTTPException as exc:
        return _form(request, transaction_id, show_account, [str(exc.detail)])
    await service.db.commit()
    response = await rows_response(request, service, txns, owner_user_id, show_account)
    return close_dialog(with_toast(response, f"Receipt attached: {document.title}"))
