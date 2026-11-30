"""Reading and writing parties.

Thin on purpose. A party is a name and a way to reach it; the
interesting rules in this milestone are about what POINTS at one, and
those live with the pointers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlmodel import col, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.schema import require_one_of
from app.core.time import utcnow
from app.services.matters.models import PARTY_KINDS, Party, sort_name_for
from app.services.shared import facade

# What callers outside matters reach for beside the service, each loaded on
# first use (``app.services.shared.facade``).
if TYPE_CHECKING:
    from app.services.matters.facts import FactService  # noqa: F401
    from app.services.matters.matters import MatterService  # noqa: F401
    from app.services.matters.models import (  # noqa: F401
        FACT_ATTRIBUTES,
        FACT_PERIODS,
        FACT_PROVENANCE,
        ITEM_KINDS,
        MATTER_CADENCES,
        MATTER_EVENT_KINDS,
        PARTICIPANT_ROLES,
        DocumentParty,
        EvidenceLink,
        Fact,
        Matter,
        MatterEvent,
        MatterParticipant,
        Request,
        RequestItem,
        SignIn,
        matter_tag,
        party_tag,
    )
    from app.services.matters.requests import RequestService  # noqa: F401

__getattr__ = facade.lazy(__name__, __file__)[0]


class PartyService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(
        self,
        *,
        name: str,
        kind: str,
        owner_user_id: int | None = None,
        sort_name: str | None = None,
        contact: dict[str, Any] | None = None,
        note: str | None = None,
    ) -> Party:
        """A new party.

        Never deduplicated by name: identity is the row. Two "Doe"
        parties are two people until somebody says otherwise, and a
        merge is a decision rather than something that happens to them.
        """
        named = " ".join((name or "").split())
        if not named:
            raise ValueError("A party needs a name.")
        require_one_of(kind, PARTY_KINDS)
        party = Party(
            owner_user_id=owner_user_id,
            kind=kind,
            name=named,
            sort_name=(sort_name or "").strip() or sort_name_for(named, kind),
            contact=contact or None,
            note=(note or "").strip() or None,
        )
        self.db.add(party)
        await self.db.flush()
        await self._adopt_mail(party)
        return party

    async def on_file(self, name: str, *, owner_user_id: int | None) -> Party | None:
        """The organization already filed under this name, any case.
        Organizations only: an agency named again (on a form, then on a
        card off its letterhead) is the one on file, while two people
        can share a name."""
        typed = " ".join((name or "").split()).casefold()
        if not typed:
            return None
        for party in await self.find(
            owner_user_id=owner_user_id, kind="organization", q=typed
        ):
            if party.name.casefold() == typed:
                return party
        return None

    async def get(self, party_id: int) -> Party | None:
        party = await self.db.get(Party, party_id)
        return party if party and party.deleted_at is None else None

    async def require(self, party_id: int) -> Party:
        """The contact a card or a tool names, or the one refusal every
        caller gives when it is not on file."""
        party = await self.get(party_id)
        if party is None:
            raise ValueError(f"No contact with id {party_id}")
        return party

    async def find(
        self,
        *,
        owner_user_id: int | None = None,
        kind: str | None = None,
        q: str | None = None,
    ) -> list[Party]:
        """Parties in filing order.

        ``find`` and not ``list``: a method named for a builtin shadows
        it inside the class, and the next annotation to say
        ``list[Party]`` resolves to this method instead of the type.
        """
        query = select(Party).where(col(Party.deleted_at).is_(None))
        if owner_user_id is not None:
            query = query.where(Party.owner_user_id == owner_user_id)
        if kind:
            query = query.where(Party.kind == kind)
        if q and q.strip():
            like = f"%{q.strip()}%"
            query = query.where(
                or_(col(Party.name).ilike(like), col(Party.sort_name).ilike(like))
            )
        return list((await self.db.exec(query.order_by(col(Party.sort_name)))).all())

    async def options(self, kind: str | None = None) -> list[dict[str, Any]]:
        """``{id, name}`` rows for a select, in filing order."""
        return [{"id": p.id, "name": p.name} for p in await self.find(kind=kind)]

    async def names(self, ids: list[int] | None = None) -> dict[int, str]:
        """id -> name, for every party or for ``ids``: the one map every
        page and tool draws a party's name from."""
        query = select(Party).where(col(Party.deleted_at).is_(None))
        if ids is not None:
            wanted = [i for i in ids if i]
            if not wanted:
                return {}
            query = query.where(col(Party.id).in_(wanted))
        return {int(p.id): p.name for p in (await self.db.exec(query)).all()}

    async def update(self, party_id: int, changes: dict[str, Any]) -> Party | None:
        """Rename, refile, or correct how to reach them.

        A rename does NOT refile: ``sort_name`` is what a reader looks
        under, and a correction to a display name ("Jim" to "James") is
        not a statement about where the row belongs. Refiling is its own
        edit, which is the whole reason the column is stored.
        """
        party = await self.get(party_id)
        if party is None:
            return None
        for field in ("name", "sort_name", "note"):
            if field in changes:
                value = " ".join(str(changes[field] or "").split())
                if field == "name" and not value:
                    raise ValueError("A party needs a name.")
                setattr(party, field, value or None if field == "note" else value)
        if "contact" in changes:
            had = party.contact
            party.contact = changes["contact"] or None
        party.updated_at = utcnow()
        self.db.add(party)
        await self.db.flush()
        if "contact" in changes:
            await self._adopt_mail(party, had=had)
        return party

    async def _adopt_mail(
        self, party: Party, had: dict[str, Any] | None = None
    ) -> None:
        """Whatever an address a contact gains already sent is theirs: one
        home for every way it gains one (a card, the Contacts page). Only
        the gained ones - an edit to a phone reads no mail."""
        from app.services.documents.domains.reading.identity import addresses_of
        from app.services.matters.mail_hooks import adopt_mail

        known = set(addresses_of(had or {}))
        gained = [a for a in addresses_of(party.contact or {}) if a not in known]
        if gained and party.id is not None:
            await adopt_mail(self.db, int(party.id), gained)

    async def remove(self, party_id: int) -> bool:
        """Soft delete. Matters and documents point here, and a hard
        delete would take the meaning of those rows with it."""
        party = await self.get(party_id)
        if party is None:
            return False
        party.deleted_at = utcnow()
        self.db.add(party)
        await self.db.flush()
        return True


async def party_or_new(
    db: AsyncSession,
    party_id: str | int | None,
    name: str | None = None,
    *,
    kind: str = "person",
    owner_user_id: int | None = None,
) -> int | None:
    """The party chosen, or the one just named - made on the way through.

    Every form that points at somebody uses this. A picker that can only
    offer rows somebody already created sends the reader to another page
    mid-sentence, and they come back having lost the four fields they
    had typed. Naming a new one is part of the sentence, not an errand.

    The typed name wins when both arrive: somebody who types a name
    after picking from the list has changed their mind about the list.
    """
    typed = " ".join((name or "").split())
    if typed:
        parties = PartyService(db)
        party = (
            await parties.on_file(typed, owner_user_id=owner_user_id)
            if kind == "organization"
            else None
        ) or await parties.create(name=typed, kind=kind, owner_user_id=owner_user_id)
        return party.id
    if party_id:
        return int(party_id)
    return None
