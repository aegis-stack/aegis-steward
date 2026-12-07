"""How to reach a contact: read off the paper filed against them
(``contact_details``), or off their own website, confirmed by fetching it
(``look_up_contact``).

Split from ``tools`` at its budget.
"""

from __future__ import annotations

from app.core.db import get_async_session
from app.core.tools import register_tool
from app.services.matters import schemas as shapes
from app.services.matters.service import PartyService


async def look_up_contact(
    name: str, domains: list[str], party_id: int | None = None
) -> shapes.WebLookup | shapes.NotFound:
    """Confirm an organization's website by FETCHING it, then read it.

    You supply the candidate domains you believe - "deltadentalins.com",
    "deltadental.com" - and the app decides. It fetches each over https
    and accepts one only if the organization's name is actually on the
    page. A parked domain, a 404 and a redirect onto somebody else's
    host all confirm NOTHING.

    Returns {'confirmed': domain or None, 'offers': [...]}. Each offer
    carries 'field', 'value', the 'url' it was read at and its 'source';
    labelled ones also carry 'label'. Propose contact.amend with those,
    putting each offer's 'source' in 'sources' exactly as given.

    ALWAYS pass party_id when the contact exists. The page is then
    checked against the address or phone already on the record - a
    postcode, a number - so "mentions their name" becomes "is the one in
    Lakeside". There is more than one organization with most names, and
    a directory listing carries a name more prominently than a home page
    does. With an empty record there is nothing to check against and the
    weaker name test stands; say so when that happens.

    NEVER report a domain this did not confirm, and never propose a
    value it did not return. When 'confirmed' is None, say plainly that
    nothing could be verified - a guess offered with a hedge is read as
    a fact by the next person to open the record. At most four
    candidates are tried, so put your best first. When none confirms and
    search is on, the app searches the name and verifies those the same
    way; 'found_by' is then "search", and you say the domain came from
    a web search, not from their own paper.
    """
    from app.services.matters.domain_lookup import on_record, web_offers

    known: set[str] = set()
    if party_id is not None:
        async with get_async_session() as db:
            try:
                party = await PartyService(db).require(party_id)
            except ValueError as e:
                return {"error": str(e)}
        known = on_record(party.contact)

    return {
        **await web_offers(name, list(domains or []), known),
        "corroborated_against": sorted(known),
    }


register_tool(
    "look_up_contact",
    look_up_contact,
    description="Confirm an organization's website by fetching it, and read it",
    effect="read",
    replace=True,
)


async def contact_details(party_id: int) -> shapes.ContactDetails | shapes.NotFound:
    """How to reach a party, read off the paper already filed against them.

    Returns {'party_id', 'name', 'offers'}: each offer carries 'field'
    (address/phone/email/website), 'value', and the 'document_id' and
    'page' it was READ FROM. Only fields the contact record is missing
    are offered; a field already filled in is never re-proposed.

    Patterns, not a model - so a page that says nothing offers nothing,
    and an offer you get is one the paper actually printed. Propose
    contact.amend with these, putting the document and page in
    'sources' so the card cites the line. Never propose a value this
    did not return: a contact detail you remember is not one you read.
    """
    from app.services.matters.lookup import contact_details as read_details

    async with get_async_session() as db:
        try:
            party = await PartyService(db).require(party_id)
        except ValueError as e:
            return {"error": str(e)}
        offers = await read_details(db, party_id)
    return {"party_id": party_id, "name": party.name, "offers": offers}


register_tool(
    "contact_details",
    contact_details,
    description="Reach fields for a contact, read off their own filed paper",
    effect="read",
    replace=True,
)
