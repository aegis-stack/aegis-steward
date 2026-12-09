"""Tests for agent registry admin operations (list, toggle, serialize)."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.domains.chat.agent_registry import (
    AgentNotFoundError,
    InvalidAgentUpdateError,
    grant_agent,
    grantable,
    list_agents,
    prompt_history,
    serialize_agent,
    set_agent_active,
    update_agent,
)
from app.services.ai.models.agents import AgentTool, ContextModule, Tool
from tests._agents import add_agent as _add_agent
from tests._deployments import add_deployment


@pytest.fixture
def session(async_db_session: AsyncSession) -> AsyncSession:
    """The root conftest's transactional async session (rolled back per
    test). A bare local engine cannot create this project's schema-qualified
    tables (finance, scheduler, ...)."""
    return async_db_session


class TestListAgents:
    async def test_lists_ordered_with_tools(self, session: AsyncSession) -> None:
        beta = await _add_agent(session, "beta")
        await _add_agent(session, "alpha")
        tool = Tool(name="save_memory")
        session.add(tool)
        await session.commit()
        await session.refresh(beta)
        await session.refresh(tool)
        session.add(AgentTool(agent_id=beta.id, tool_id=tool.id))
        await session.commit()

        agents = await list_agents(session=session)

        assert [a.slug for a in agents] == ["alpha", "beta"]
        assert [t.name for t in agents[1].tools] == ["save_memory"]


class TestGrants:
    """An agent's grants are edited where its other fields are
    (``update_agent``): every surface, API, CLI and drawer, goes through it."""

    @pytest.mark.queryspy(allow_n_plus_one=True)  # two edits in turn
    async def test_tools_and_modules_are_set_as_given(
        self, session: AsyncSession
    ) -> None:
        await _add_agent(session, "assistant", context_modules=["old"])
        session.add_all(
            [
                Tool(name="ledger"),
                Tool(name="health"),
                ContextModule(slug="app_map", name="App map", context_key="app_map"),
            ]
        )
        await session.commit()

        updated = await update_agent(
            "assistant",
            {"tools": ["ledger", "health"], "context_modules": ["app_map"]},
            session=session,
        )

        assert sorted(t.name for t in updated.tools) == ["health", "ledger"]
        assert updated.context_modules == ["app_map"]
        emptied = await update_agent("assistant", {"tools": []}, session=session)
        assert emptied.tools == []

    async def test_grantable_is_tool_names_and_modules_by_priority(
        self, session: AsyncSession
    ) -> None:
        """What the drawer offers: names, not rows, and each module as
        (slug, name), lowest priority number first."""
        session.add_all(
            [
                Tool(name="ledger"),
                Tool(name="health"),
                ContextModule(slug="late", name="Late", context_key="l", priority=90),
                ContextModule(slug="early", name="Early", context_key="e", priority=5),
            ]
        )
        await session.commit()

        offered = await grantable(session)

        assert offered.tools == ["health", "ledger"]
        assert offered.modules == [("early", "Early"), ("late", "Late")]

    @pytest.mark.queryspy(allow_n_plus_one=True)  # edits in turn
    async def test_grant_and_revoke_touch_only_what_is_named(
        self, session: AsyncSession
    ) -> None:
        """One name added or taken off; the rest of its grants stay, read
        and written in the one session."""
        await _add_agent(session, "assistant", context_modules=["app_map"])
        session.add_all([Tool(name="ledger"), Tool(name="health")])
        await session.commit()
        await update_agent("assistant", {"tools": ["ledger"]}, session=session)

        granted = await grant_agent("assistant", tools=["health"], session=session)
        assert [t.name for t in granted.tools] == ["ledger", "health"]
        assert granted.context_modules == ["app_map"]
        revoked = await grant_agent(
            "assistant", tools=["ledger"], revoke=True, session=session
        )
        assert [t.name for t in revoked.tools] == ["health"]

    @pytest.mark.queryspy(allow_n_plus_one=True)  # edits in turn
    async def test_an_unknown_tool_or_module_is_refused(
        self, session: AsyncSession
    ) -> None:
        """A name with no row would be granted nothing, silently."""
        await _add_agent(session, "assistant")

        with pytest.raises(InvalidAgentUpdateError, match="nowhere"):
            await update_agent("assistant", {"tools": ["nowhere"]}, session=session)
        with pytest.raises(InvalidAgentUpdateError, match="nothing"):
            await update_agent(
                "assistant", {"context_modules": ["nothing"]}, session=session
            )


class TestSetAgentActive:
    async def test_toggle_persists_and_stamps_the_edit(
        self, session: AsyncSession
    ) -> None:
        before = (await _add_agent(session, "assistant")).updated_at

        updated = await set_agent_active("assistant", False, session=session)
        assert updated.is_active is False

        agents = await list_agents(session=session)
        assert agents[0].is_active is False
        assert updated.updated_at > before  # every process's cache drops it

    async def test_unknown_slug_raises(self, session: AsyncSession) -> None:
        with pytest.raises(AgentNotFoundError):
            await set_agent_active("ghost", True, session=session)


class TestUpdateAgent:
    async def test_partial_update_persists_and_stamps_the_edit(
        self, session: AsyncSession
    ) -> None:
        before = (await _add_agent(session, "assistant")).updated_at

        updated = await update_agent(
            "assistant",
            {"system_prompt": "You are terse.", "temperature": 0.1},
            session=session,
        )

        assert updated.system_prompt == "You are terse."
        assert updated.temperature == 0.1
        # Untouched fields survive a partial update.
        assert updated.name == "Assistant"
        assert updated.updated_at > before  # every process's cache drops it

    async def test_invalid_values_are_rejected(self, session: AsyncSession) -> None:
        await _add_agent(session, "assistant")

        with pytest.raises(InvalidAgentUpdateError):
            await update_agent("assistant", {"temperature": 9.0}, session=session)
        with pytest.raises(InvalidAgentUpdateError):
            await update_agent("assistant", {"system_prompt": "  "}, session=session)
        with pytest.raises(InvalidAgentUpdateError):
            await update_agent("assistant", {"slug": "hijack"}, session=session)
        with pytest.raises(InvalidAgentUpdateError):
            await update_agent("assistant", {"call_length": "chatty"}, session=session)

    async def test_null_required_fields_are_rejected_cleanly(
        self, session: AsyncSession
    ) -> None:
        """JSON null on a non-nullable field is a validation error, not a 500."""
        await _add_agent(session, "assistant")

        for field in (
            "name",
            "temperature",
            "max_tokens",
            "system_prompt",
            "is_active",
        ):
            with pytest.raises(InvalidAgentUpdateError):
                await update_agent("assistant", {field: None}, session=session)

    async def test_no_deployment_means_the_active_default(
        self, session: AsyncSession
    ) -> None:
        on = await add_deployment(session, "gpt-x", "openai")
        await _add_agent(session, "assistant", deployment_id=on)

        updated = await update_agent(
            "assistant", {"deployment_id": None}, session=session
        )

        assert updated.deployment_id is None
        assert serialize_agent(updated)["model_id"] is None

    async def test_a_deployment_serializes_as_its_model_and_provider(
        self, session: AsyncSession
    ) -> None:
        await _add_agent(session, "assistant")
        on = await add_deployment(session, "gpt-6-luna", "openai")

        updated = await update_agent(
            "assistant", {"deployment_id": on}, session=session
        )

        shown = serialize_agent(updated)
        assert (shown["deployment_id"], shown["model_id"], shown["provider"]) == (
            on,
            "gpt-6-luna",
            "openai",
        )


class TestPromptHistory:
    """The row is the prompt, and every change to it is recorded."""

    async def test_a_new_prompt_is_recorded_with_why(
        self, session: AsyncSession
    ) -> None:
        await _add_agent(session, "helper")

        await update_agent(
            "helper",
            {"system_prompt": "Be terse."},
            session=session,
            source="cli",
            note="too chatty",
        )
        await update_agent("helper", {"system_prompt": "Be kind."}, session=session)

        history = await prompt_history("helper", session=session)
        assert [(c.system_prompt, c.source, c.note) for c in history] == [
            ("Be kind.", "dashboard", None),  # newest first
            ("Be terse.", "cli", "too chatty"),
        ]

    async def test_a_same_prompt_or_another_field_records_nothing(
        self, session: AsyncSession
    ) -> None:
        await _add_agent(session, "helper")

        await update_agent(
            "helper",
            {"system_prompt": "You are helpful.", "temperature": 0.2},
            session=session,
        )

        assert await prompt_history("helper", session=session) == []

    async def test_an_unknown_agent_has_no_history(self, session: AsyncSession) -> None:
        with pytest.raises(AgentNotFoundError):
            await prompt_history("ghost", session=session)


class TestSerializeAgent:
    async def test_serializes_full_shape(self, session: AsyncSession) -> None:
        await _add_agent(
            session,
            "assistant",
            context_modules=["diet"],
            knowledge_base_ids=["kb-food"],
        )

        # Serialize an eager-loaded row (the shape API consumers get).
        agents = await list_agents(session=session)
        payload = serialize_agent(agents[0])

        assert payload["slug"] == "assistant"
        assert payload["is_active"] is True
        assert payload["tools"] == []
        assert payload["context_modules"] == ["diet"]
        assert payload["knowledge_base_ids"] == ["kb-food"]
        assert payload["system_prompt"] == "You are helpful."
        assert payload["extends"] is None


class TestCodeModeField:
    async def test_update_accepts_code_mode_and_stamps_the_edit(
        self, session: AsyncSession
    ) -> None:
        before = (await _add_agent(session, "assistant")).updated_at

        updated = await update_agent("assistant", {"code_mode": True}, session=session)

        assert updated.code_mode is True
        assert updated.updated_at > before  # every process's cache drops it

    async def test_code_mode_rejects_null(self, session: AsyncSession) -> None:
        await _add_agent(session, "assistant")

        with pytest.raises(InvalidAgentUpdateError):
            await update_agent("assistant", {"code_mode": None}, session=session)

    async def test_serialize_includes_code_mode(self, session: AsyncSession) -> None:
        await _add_agent(session, "assistant", code_mode=True)

        agents = await list_agents(session=session)

        assert serialize_agent(agents[0])["code_mode"] is True
