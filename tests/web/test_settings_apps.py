"""Settings > Apps: the agents a person signed in to Steward (and the
tokens they made by hand), each disconnectable, in the app they use rather
than Overseer, which a household member may never open."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.mcp import tokens
from app.components.mcp.models.tokens import McpToken
from app.components.web_frontend.routes.mcp_connect import APPS
from app.models.user import User
from tests.web.dom import none, one, select, text

# Signed in for real: an app is the person's who let it in.
pytestmark = pytest.mark.usefixtures("sign_in_on")


@pytest.fixture
async def connected(async_db_session: AsyncSession, auth_user: User) -> McpToken:
    row, _ = await tokens.create(
        async_db_session, auth_user.id, "Claude Code (steward)", "read", client_id="c1"
    )
    await async_db_session.commit()
    return row


@pytest.mark.parametrize("path_client", ["authenticated_client", "hx_user"])
def test_each_connected_app_is_listed(
    request: pytest.FixtureRequest, path_client: str, connected: McpToken
) -> None:
    page = request.getfixturevalue(path_client).get(APPS).text

    (row,) = select(page, "#apps tbody tr")
    assert "Claude Code (steward)" in text(row)


def test_a_fragment_has_no_shell(hx_user: TestClient, connected: McpToken) -> None:
    none(hx_user.get(APPS).text, "html")


def test_it_is_a_settings_tab(authenticated_client: TestClient) -> None:
    tab = one(authenticated_client.get(APPS).text, "#settings-nav [aria-current=page]")
    assert text(tab) == "Apps"


def test_nothing_connected_says_so(authenticated_client: TestClient) -> None:
    none(authenticated_client.get(APPS).text, "#apps tbody tr")


def test_disconnect_asks_first(hx_user: TestClient, connected: McpToken) -> None:
    asked = hx_user.get(f"{APPS}/{connected.id}/disconnect").text

    one(asked, f"[hx-delete='{APPS}/{connected.id}']")


async def test_disconnected_it_is_refused(
    hx_user: TestClient,
    connected: McpToken,
    async_db_session: AsyncSession,
    auth_user: User,
) -> None:
    response = hx_user.delete(f"{APPS}/{connected.id}")

    assert response.status_code == 200
    assert await tokens.live(async_db_session, auth_user.id) == []


def test_someone_elses_is_not_found(hx_user: TestClient) -> None:
    assert hx_user.delete(f"{APPS}/999999").status_code == 404
