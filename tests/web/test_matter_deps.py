"""Matters and contact pages work in the request's one session."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.matters.service import MatterService, PartyService

TITLE = "Renewal in this session"


@pytest.fixture
async def case(async_db_session: AsyncSession) -> dict[str, int]:
    party = await PartyService(async_db_session).create(name="James Doe", kind="person")
    matter = await MatterService(async_db_session).open(
        title=TITLE, subject_party_id=party.id
    )
    await async_db_session.commit()
    return {"matter": matter.id, "party": party.id}


@pytest.mark.parametrize(
    "path",
    [
        "/matters",
        "/matters/{matter}",
        "/matters/{matter}/asked",
        "/matters/{matter}/facts",
        "/matters/{matter}/papers",
        "/matters/{matter}/spent",
        "/matters/{matter}/timeline",
        "/matters/{matter}/answers",
        "/contacts/{party}/matters",
    ],
)
def test_a_page_reads_the_requests_session(
    client: TestClient, case: dict[str, int], path: str
) -> None:
    response = client.get(path.format(**case))

    assert response.status_code == 200
    assert TITLE in response.text


@pytest.mark.parametrize(
    "path",
    [
        "/matters/{matter}/cadence",
        "/matters/{matter}/participants/new",
        "/matters/{matter}/events/new",
        "/matters/{matter}/documents/new",
        "/matters/{matter}/requests/new",
        "/matters/{matter}/facts/new",
        "/contacts/{party}",
        "/contacts/{party}/facts",
        "/contacts/{party}/paid",
    ],
)
def test_a_dialog_or_tab_finds_the_row_in_the_requests_session(
    client: TestClient, case: dict[str, int], path: str
) -> None:
    assert client.get(path.format(**case)).status_code == 200
