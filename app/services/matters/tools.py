"""Matter host tools: the case surface Illiana works from.

The read half of ST-12. Deliberately few and wide, the same call the
finance tools made: results land in the code-mode sandbox rather than
the prompt, so one broad payload beats a catalog of question-shaped
tools.

NOT the snapshot. What is true about money is injected every turn
because almost every question touches it; a matter is relevant on the
days it is open and invisible the rest of the year, so putting it in
the snapshot would buy tokens on every message to answer a question
nobody asked.

Every write stays a proposal. There is no write tool here - working a
matter adds change types, not tools.
"""

from __future__ import annotations

from app.core.db import get_async_session
from app.core.formatting import iso_date, row_matches
from app.core.tools import register_tool
from app.services.ai.service import document_text
from app.services.documents.domains.extraction.dispatch import (
    start_extraction,
    wait_for_extraction,
)
from app.services.documents.domains.shelf.finding import SHELF_PAGE, WHOLE_CASE
from app.services.documents.models import DOCUMENT_KINDS
from app.services.documents.queries import tagged_with
from app.services.documents.service import DocumentService
from app.services.finance.service import links
from app.services.finance.utils import current_date
from app.services.matters import ledger_figures
from app.services.matters import schemas as shapes
from app.services.matters.drawing import titles as paper_titles
from app.services.matters.facts import FactService, monthly_cents
from app.services.matters.matters import MatterService
from app.services.matters.models import (
    FACT_ATTRIBUTES,
    PARTY_TAG_PREFIX,
    matter_tag,
    party_tag,
)
from app.services.matters.queries import letters_on_open_cases
from app.services.matters.relations import relations_for
from app.services.matters.requests import RequestService, needed, overdue, standing
from app.services.matters.service import PartyService

ATTRIBUTE_LABELS = dict(FACT_ATTRIBUTES)


async def parties() -> shapes.Parties:
    """The people and organizations the app knows about.

    Returns a dict with key 'parties': a list of entries carrying 'id',
    'name', 'kind' ("person" or "organization"), 'sort_name', 'contact',
    'document_ids' - the paper filed against them (a pension fund's
    statements, an agency's letters, their mail), each readable with
    `paper`; "what has X sent?" is this list, titled and dated by
    `documents(party_id=...)`, never only the last few days of `arrivals`
    - and
    'policy_ids' (what an insurer wrote) / 'covered_by_policy_ids' (what
    covers a person), each readable with `policies`, and 'transactions':
    the charges filed with them ('items', 'total_cents' signed - "what
    have we paid this dentist"; file one with propose("transaction.link",
    {"transaction_id", "party_id"})), and 'relations': "spouse of", "parent
    of", "child of", "related to" another party (propose contact.relate
    {"party_id", "related_party_id", "relation": spouse|parent|other} to
    record one; parent means party_id is the parent). The
    ids are what every other matter tool reports and what a proposal's
    payload names - a party cannot be addressed by name.
    """
    from app.services.documents.queries import document_ids_by_tag_prefix
    from app.services.insurance.service import InsuranceService

    async with get_async_session() as db:
        found = await PartyService(db).find()
        paper = await document_ids_by_tag_prefix(db, PARTY_TAG_PREFIX)
        policies = await InsuranceService(db).policies_covering_any()
        paid = await links.filed(db, [party_tag(p.id) for p in found])
        related = await relations_for(db, [p.id for p in found])
    return {
        "parties": [
            {
                "id": party.id,
                "name": party.name,
                "kind": party.kind,
                "sort_name": party.sort_name,
                "contact": party.contact or {},
                "note": party.note,
                "document_ids": paper.get(party_tag(party.id), []),
                # What they wrote and what covers them: policies() has the rest.
                "policy_ids": [
                    p.id for p in policies if p.insurer_party_id == party.id
                ],
                "covered_by_policy_ids": [
                    p.id for p in policies if party.id in (p.covered_party_ids or [])
                ],
                "transactions": paid[party_tag(party.id)],
                "relations": related[party.id],
            }
            for party in found
        ]
    }


async def matters(status: str = "open") -> shapes.Matters:
    """The cases letters belong to.

    Args:
        status: "open", "closed" or "all".

    Returns a dict with key 'matters': a list of entries carrying 'id',
    'title', 'kind', 'reference' (the agency's OWN number, which is what
    two letters agree about), 'note' (matter.amend changes it), 'status', 'opened_on', 'subject',
    'counterpart', 'participants' (role and party), 'requests'
    (counts of open and total, plus 'next_due' and 'overdue_count') and
    'transactions': the charges filed with the case ('items', and
    'total_cents' signed - what the case has cost) and 'documents' (how
    many are filed on it; documents(matter_id=) lists them). File a charge with a
    case with propose("transaction.link", {"transaction_id", "matter_id"}),
    when asked or when a charge plainly belongs to an open case; "unlink":
    true takes it off. One charge can be on more than one case.
    """
    wanted = None if status == "all" else status
    async with get_async_session() as db:
        service = MatterService(db)
        requests = RequestService(db)
        found = await service.find(status=wanted)
        names = await PartyService(db).names()
        spent = await links.filed(db, [matter_tag(m.id) for m in found])
        papers = await tagged_with(db, [matter_tag(m.id) for m in found])
        rows = []
        for matter in found:
            people = await service.participants(matter.id)
            asked = await requests.for_matter(matter.id)
            today = current_date()
            standing_requests = [one for one in asked if one.status == "open"]
            due = [one.due_on for one in standing_requests if one.due_on]
            rows.append(
                {
                    "id": matter.id,
                    "title": matter.title,
                    "kind": matter.kind,
                    "reference": matter.reference,
                    "note": matter.note,
                    "status": matter.status,
                    "opened_on": iso_date(matter.opened_on),
                    "subject": names.get(matter.subject_party_id or -1),
                    "counterpart": names.get(matter.counterpart_party_id or -1),
                    "participants": [
                        {"role": link.role, "party_id": party.id, "party": party.name}
                        for link, party in people
                    ],
                    "requests": {
                        "open": len(standing_requests),
                        "total": len(asked),
                        "next_due": iso_date(min(due)) if due else None,
                        "overdue_count": sum(1 for one in asked if overdue(one, today)),
                    },
                    "transactions": spent[matter_tag(matter.id)],
                    "documents": len(papers.get(matter_tag(matter.id), [])),
                }
            )
    return {"matters": rows}


async def matter(case: int | str) -> shapes.WholeMatter | shapes.NotFound:
    """One case, whole, in one call, and its card drawn for them: what is
    left on it, whether the paper is there, whose it is, what comes in for
    them. It is ONE line, printed whole, never picked apart field by field:

        print(await matter(case="medicaid"))

    Args:
        case: Its id, or words from its title, kind or reference
            ("medicaid", "root canal").

    Returns 'matter' (its `matters` row), 'asks' ({'open', 'total'}: the
    ITEMS asked for - the row's 'requests' counts letters), 'accounts'
    (the accounts of whoever the case is ABOUT, each with its 'statements'
    on the case: what a demand for "every account" means, never ours),
    'requests' (every letter on it, its items as `requests` gives them; an open
    item with 'found' has its papers here already, as 'on_file' says; an
    income one's 'known' says if what we know of it is what they want),
    'attach' (what attaches them: propose_many("document.evidence_link",
    attach), as it is, once they say to),
    'documents' (its paper, as `documents` lists it) and 'facts' (as
    `facts` gives them). Words that match no case, or more than one,
    return an 'error' naming the cases there are.
    """
    rows = (await matters(status="all"))["matters"]
    if isinstance(case, int):
        found = [row for row in rows if row["id"] == case]
    else:
        found = [
            row
            for row in rows
            if row_matches(case, (row["title"], row["kind"], row["reference"]))
        ]
    if len(found) != 1:
        named = ", ".join(f"{row['title']} ({row['id']})" for row in found or rows)
        return {"error": f"{len(found)} cases match {case!r}: {named}"}
    row = found[0]
    filed = (await documents(matter_id=row["id"]))["documents"]
    asked = (await requests(matter_id=row["id"], outstanding=False))["requests"]
    known = (await facts(matter_id=row["id"]))["facts"]
    async with get_async_session() as db:
        theirs = await ledger_figures.their_accounts(db, row["id"], filed)
        ledger_figures.mark_found(asked, filed, theirs)
        ledger_figures.mark_known(asked, known)
        attach = await ledger_figures.attachments(db, row["id"], asked)
    return {
        "matter": row,
        "accounts": theirs,
        "asks": {
            "open": sum(r["needed"] for r in asked if r["status"] == "open"),
            "total": sum(r["total"] for r in asked),
        },
        "requests": asked,
        "documents": filed,
        "facts": known,
        "attach": attach,
    }


async def requests(
    matter_id: int | None = None, outstanding: bool = True
) -> shapes.Requests:
    """What has been asked for, by when, and what still stands.

    Args:
        matter_id: Limit to one case; omit for every case.
        outstanding: True reports only what is still needed: open requests,
            each with the items nothing settles yet - the ones already
            answered are left out of 'items' and counted in 'settled'. False
            reports every request with every item.

    Returns a dict with key 'requests': a list of entries carrying 'id',
    'matter_id', 'matter', 'received_on', 'due_on', 'status', 'overdue'
    (read off the due date and today, never stored), 'settled', 'needed'
    (how many still are), 'total' (ever asked for) and 'items'. Each item
    carries 'id', 'ordinal', 'asked' (the sentence AS WRITTEN, which is the
    wording you are held to), 'option_group' (items sharing one are
    alternatives: any ONE of them settles it), 'ask' (our normalisation),
    'as_of', 'status' and 'document_id' - the paper that answers it, or null
    where nothing does yet. Whether its paper is here all the same, only to
    attach, is ``matter``'s to say.
    """
    today = current_date()
    async with get_async_session() as db:
        service = RequestService(db)
        cases = await MatterService(db).find(status=None if matter_id else "open")
        titles = {case.id: case.title for case in cases}
        letters = (
            await service.for_matter(matter_id)
            if matter_id
            else await letters_on_open_cases(db)
        )
        if outstanding:
            letters = [one for one in letters if one.status == "open"]
        items_of = await service.items_of([one.id for one in letters])
        papers = await paper_titles(db, [one.document_id for one in letters])
        rows = []
        for one in letters:
            items = items_of[one.id]
            settled, total = standing(items)
            letter = papers.get(one.document_id or 0)
            rows.append(
                {
                    "id": one.id,
                    "matter_id": one.matter_id,
                    "matter": titles.get(one.matter_id),
                    # The letter the asks came from: read it with `paper`.
                    "letter_document_id": one.document_id,
                    "letter": letter["title"] if letter else None,
                    "received_on": iso_date(one.received_on),
                    "due_on": iso_date(one.due_on),
                    "status": one.status,
                    "overdue": overdue(one, today),
                    "settled": settled,
                    "needed": total - settled,
                    "total": total,
                    "note": one.note,
                    "items": [
                        {
                            "id": item.id,
                            "ordinal": item.ordinal,
                            "asked": item.asked,
                            "option_group": item.option_group,
                            "ask": item.ask,
                            "as_of": iso_date(item.as_of),
                            "status": item.status,
                            "resolution": item.resolution,
                            "document_id": item.document_id,
                        }
                        for item in (needed(items) if outstanding else items)
                    ],
                }
            )
    return {"requests": rows}


async def facts(
    subject_party_id: int | None = None,
    matter_id: int | None = None,
    account_id: int | None = None,
    attribute: str | None = None,
) -> shapes.Facts:
    """What can be said about someone's money, and how it is known.

    Args:
        subject_party_id: Whose money.
        matter_id: The case the facts were gathered for.
        account_id: The account they are about - a pension's monthly
            figure, its plan, the number it is known by.
        attribute: One of gross_income, net_income, account_balance,
            resource_value, premium, other.

    Returns a dict with key 'facts': entries carrying 'id', 'subject',
    'attribute', 'label' (what the source calls it), 'value_cents',
    'period' ("once", "day", "week", "month", "year"),
    'monthly_cents' (the rate read as a month - OUR arithmetic, not the
    source's words), 'text_value', 'as_of', 'provenance' ("stated",
    "document" or "ledger"), 'document_id', 'page', 'source_note',
    'source_url' (the page it was read off) and 'verified'.

    Two facts for the same subject, attribute and date are deliberate: a
    deposit and a benefit letter disagree because GROSS income is the
    deposit plus what was withheld before it arrived. Report both with
    their sources; do not reconcile them.
    """
    async with get_async_session() as db:
        found = await FactService(db).find(
            subject_party_id=subject_party_id,
            matter_id=matter_id,
            account_id=account_id,
            attribute=attribute,
        )
        names = await PartyService(db).names()
    return {
        "facts": [
            {
                "id": fact.id,
                "subject_party_id": fact.subject_party_id,
                "subject": names.get(fact.subject_party_id),
                "matter_id": fact.matter_id,
                "account_id": fact.account_id,
                "attribute": fact.attribute,
                "attribute_label": ATTRIBUTE_LABELS.get(fact.attribute),
                "label": fact.label,
                "value_cents": fact.value_cents,
                "period": fact.period,
                "monthly_cents": monthly_cents(fact.value_cents, fact.period),
                "text_value": fact.text_value,
                "as_of": iso_date(fact.as_of),
                "provenance": fact.provenance,
                "document_id": fact.document_id,
                "page": fact.page,
                "source_note": fact.source_note,
                "source_url": fact.source_url,
                "verified": fact.verified,
                "note": fact.note,
            }
            for fact in found
        ]
    }


async def paper(document_id: int) -> shapes.DocumentText | shapes.NotFound:
    """The text of one document on file, page by page - the letter a
    request came from, a statement attached to an ask, a fact's source.
    The ids come from `matters`, `requests` and `facts` ('document_id'),
    `documents` ('id'), and mail: `arrivals` gives each message's
    'letter_id' and its attachments' 'document_id'. Asked what a message
    or a sender SAYS, read it here; a subject line is not its contents.

    A document already read comes straight back. One never read is
    handed to the worker to read (a scanned page with no text layer goes
    to the vision model when one is configured) and this WAITS for it -
    a few minutes for a long scan - then returns the text in the same
    call. Only if the read outlasts the wait does this return with
    'read' False and 'reading' set; then say it is still being read and
    call again. An unreadable page is named in place, so a page that
    said nothing is never mistaken for one nobody read.

    Returns 'id', 'title', 'kind', 'media_type', 'page_count', 'dated',
    'read', 'reading' (the job id, only while still on the worker), 'text'
    (each page under '--- page N ---') and 'figures' kept on it.
    """
    async with get_async_session() as db:
        document = await DocumentService(db).get(document_id)
        if document is None:
            return {"error": f"No document with id {document_id}"}
        text = await document_text(db, document_id, None)
    reading = None
    if text is None:
        job_id = await start_extraction(document_id, owner_user_id=None, force=False)
        if await wait_for_extraction(job_id) == "running":
            reading = job_id
        else:
            async with get_async_session() as db:
                text = await document_text(db, document_id, None)
    return {
        "id": document.id,
        "title": document.title,
        "kind": document.kind,
        "media_type": document.media_type,
        "page_count": document.page_count,
        "dated": iso_date(document.document_date),
        "read": bool(text),
        "reading": reading,
        "text": text or "",
        "figures": (document.meta_data or {}).get("figures") or {},
    }


async def documents(
    q: str | None = None,
    kind: str | None = None,
    unattributed: bool = False,
    matter_id: int | None = None,
    party_id: int | None = None,
) -> shapes.Shelf:
    """What is on the shelf, by NAME rather than id: {'documents', 'total',
    'by_kind'} - the newest {page} of the 'total' that matched, and every
    match by kind ("what paperwork do I have?" is that one call). Whether a
    CASE has its paper ("do we have the statements?" of a renewal) is
    `matter`, not this. Each has
    'id', 'title', 'kind', 'form_type', 'tax_year', 'document_date',
    'pages', 'accounts' (what a statement is OF: each {'account_id',
    'account', 'whose'}, whose null for ours), 'from' (a LIST of {'party_id','name'}; empty: untagged). 'q' matches the title - "county letter", "delta invoice" -
    which is what a person has to go on; 'kind' is one of {kinds};
    'matter_id' is a case's paper, all of it (never match titles); 'party_id' is what
    is filed under that contact, mail included - "what has the school
    sent?" (find the contact with `parties` first); 'unattributed=True' is
    the working queue, documents NOBODY is tagged on. Then `paper` reads
    one, and document.metadata says what it is and who sent it.
    """
    from app.services.documents.domains.shelf import shelf

    tag = party_tag(party_id) if party_id is not None else None
    tag = matter_tag(matter_id) if matter_id is not None else tag
    async with get_async_session() as db:
        found, total, by_kind = await shelf(
            db,
            q=q,
            kind=kind,
            tag=tag,
            unattributed=unattributed,
            page_size=SHELF_PAGE if matter_id is None else WHOLE_CASE,
        )
    return {"documents": found, "total": total, "by_kind": by_kind}


# The kinds and the page size from their one homes: typed out here, the
# list had already missed one kind by the time tax arrived (#138).
documents.__doc__ = (
    (documents.__doc__ or "")
    .replace("{kinds}", ", ".join(DOCUMENT_KINDS))
    .replace("{page}", str(SHELF_PAGE))
)


register_tool(
    "documents",
    documents,
    description="What is on the shelf, searchable by title and by who sent it",
    effect="read",
    replace=True,
)


for name, func, description in (
    ("parties", parties, "The people and organizations a matter involves, with ids"),
    ("matters", matters, "Cases, who is in them, and what is outstanding on each"),
    (
        "matter",
        matter,
        "One case by name or id: its letters and asks, papers and facts",
    ),
    (
        "requests",
        requests,
        "What was asked for, by when, what is answered and what is missing",
    ),
    ("facts", facts, "What can be said about someone's money, with where it came from"),
    (
        "paper",
        paper,
        "The text of a document on file; queued for reading if it never was",
    ),
):
    register_tool(name, func, description=description, effect="read", replace=True)

# How to reach a contact and the card a case draws live in their own
# modules; importing them here keeps "import tools" the one line that
# registers the whole case surface.
from app.services.matters import case_card, contact_tools  # noqa: E402,F401
