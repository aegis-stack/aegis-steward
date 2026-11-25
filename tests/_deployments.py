"""A catalog deployment for a test agent to run on: one model, served by
one org (``agent.deployment_id``)."""

from __future__ import annotations

from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.models.llm import LargeLanguageModel, LLMDeployment, LLMOrg


def cataloged(model_id: str, org: str, *, mode: str = "chat") -> LargeLanguageModel:
    """``model_id`` served by ``org`` (its slug and name), unsaved, its
    org attached (added with it)."""
    vendor = LLMOrg(slug=org, name=org)
    return LargeLanguageModel(
        model_id=model_id,
        title=model_id,
        mode=mode,
        context_window=8000,
        served_by=vendor,
    )


def deployment(
    model_id: str, org: str, *, mode: str = "chat", **fields: Any
) -> LLMDeployment:
    """``cataloged``'s model deployed by its org, unsaved; ``fields`` are
    the deployment's own (``function_calling``, ``output_max_tokens``).
    Sync or async."""
    model = cataloged(model_id, org, mode=mode)
    return LLMDeployment(llm=model, org=model.served_by, **fields)


async def add_deployment(session: AsyncSession, model_id: str, org: str) -> int:
    """``deployment`` committed; its id."""
    made = deployment(model_id, org)
    session.add(made)
    await session.commit()
    assert made.id is not None
    return made.id
