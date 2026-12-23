"""AI fixture/seed data system.

Provides seed data for LLM vendors, models, pricing, and the default
agent registry row.
"""

from typing import Any

from sqlmodel import Session

from app.services.ai.fixtures.agent_fixtures import built_in_agents, load_agent_fixtures
from app.services.ai.fixtures.llm_fixtures import load_all_llm_fixtures
from app.services.finance.service import (
    context_module_definitions,
    finance_agent_definitions,
)
from app.services.mail.tools import DEFAULT_AGENT_TOOLS as MAIL_TOOLS


def _service_agents() -> list[dict[str, Any]]:
    """The agents other services seed."""
    return [
        *finance_agent_definitions(),
    ]


def agent_definitions() -> list[dict[str, Any]]:
    """Every agent this app seeds, as its code has them now."""
    return [*built_in_agents(), *_service_agents()]


def load_agent_registry_fixtures(session: Session) -> dict[str, int]:
    """The agent registry alone: agents, context modules, and tool rows.

    Split out from the full set because startup runs it on every boot: the
    LLM catalog fixtures are a much larger static seed and belong to their
    own (rarer) path. Service-owned agents and modules seed with the
    built-in ones, in one lookup each: a project that has the finance
    service gets its analyst without a second seeding step. A service's
    tools for the default agent (Overseer's chat) join her seed: granted
    when they first appear (``grant_new``).
    """
    return load_agent_fixtures(
        session,
        _service_agents(),
        context_module_definitions(),
        assistant_tools=MAIL_TOOLS,
    )


def load_all_ai_fixtures(session: Session) -> dict[str, int]:
    """Load every AI seed set (LLM catalog + agent registry)."""
    counts = load_all_llm_fixtures(session)
    counts.update(load_agent_registry_fixtures(session))
    return counts


__all__ = [
    "agent_definitions",
    "load_agent_fixtures",
    "load_agent_registry_fixtures",
    "load_all_ai_fixtures",
    "load_all_llm_fixtures",
]
