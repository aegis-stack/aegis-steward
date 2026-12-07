"""A local model's read of the chat's opening, done before anyone asks.

A local model reads a new conversation's whole opening (her prompt, her
tools) before its first word: Inkling took 141s over 36K tokens, then 0.4s
for every question after (2026-11-28). ``warm_chat`` reads it at startup
and on a model switch, on the worker, so the first question meets a warm
cache. On llama.cpp the read is also saved to disk, and a freshly loaded
model has it restored in 0.2s instead of read again; a changed prompt
reads only from where it changed, and is saved again.

The chat that is warmed names itself (``keep_warm``): one, the web chat.
"""

import asyncio
from contextlib import suppress
import re
from typing import Any

from pydantic_ai import Agent

from app.core.discovery import present
from app.core.log import logger
from app.services.ai.domains.chat.attachments import build_user_content
from app.services.ai.domains.llm.model_factory import _server_extras
from app.services.ai.domains.llm.waiting import say_warming, watch_prefill
from app.services.ai.models import AIProvider, Conversation, MessageRole
from app.services.ai.models.provider_names import LOCAL_PROVIDERS

# Stands in for the first question: the opening before it is the same.
QUESTION = "Hello."
WARM_JOB = "warm-chat:"
# A warm cache still reads the question's last few tokens again.
_SAVE_PAST = 64

_target: tuple[str | None, str] | None = None


def keep_warm(agent_slug: str | None, user_id: str) -> None:
    """The chat ``warm_chat`` reads ahead for: its agent, as ``user_id``."""
    global _target
    _target = (agent_slug, user_id)


async def chat_runs_on() -> tuple[str, str] | None:
    """(provider, model) the warmed chat runs on: its agent's deployment,
    else the model picked, as this process holds it (a switch has just set
    it; at startup the hook reads it first)."""
    if _target is None:
        return None
    from app.core.config import settings
    from app.services.ai.domains.chat.agent_loader import resolve_agent
    from app.services.ai.domains.llm.config import AIServiceConfig

    slug = _target[0]
    agent = await resolve_agent(slug) if slug else await resolve_agent()
    config = AIServiceConfig.from_settings(settings).for_agent(agent)
    return config.provider, config.model


async def enqueue_warm(*, loaded: str | None = None) -> None:
    """Hand the warm-up to the worker (at startup, after a model switch)
    when the chat runs on a local model (``chat_runs_on``); after a load
    (the Overseer's), only when ``loaded`` is that model. Never fails its
    caller: the first question then reads the opening instead."""
    try:
        run = await chat_runs_on()
    except Exception as exc:  # noqa: BLE001 - the app goes on regardless
        logger.warning(f"Chat warm-up: what the chat runs on is unread ({exc})")
        return
    if run is None or _target is None:
        return
    provider, model = run
    if provider not in LOCAL_PROVIDERS or (loaded and loaded != model):
        return
    try:
        from app.components.worker import pools
        from app.core.constants import QueueName

        await pools.enqueue_task(
            "warm_chat_task",
            QueueName.SYSTEM,
            *_target,
            # One per model at a time: a second (a restart, a quick switch)
            # would wait on the one slot behind the first, and so would
            # the first question (2026-11-29).
            _job_id=WARM_JOB + model,
        )
    except RuntimeError:  # arq refused the id: that model's is queued
        logger.info(f"Chat warm-up: {model}'s is already queued")
    except Exception as exc:  # noqa: BLE001 - the app goes on regardless
        logger.warning(f"Could not queue the chat warm-up: {exc}")


def _engine(provider: str) -> Any:
    """llama.cpp's engine, which saves and restores a read; None elsewhere."""
    if provider != AIProvider.LLAMACPP or not present("app.components.inference"):
        return None
    from app.components.inference import get_inference_engine

    return get_inference_engine(provider)


async def warm_chat(ai: Any, agent_slug: str | None, user_id: str) -> int | None:
    """Read the chat's opening into the local model's cache, as a first
    turn sends it (``_build_turn``), one token long and kept nowhere.
    The tokens it read, or None on a hosted model."""
    from app.services.ai.service.chat import held_agent

    config = ai.config
    conversation = Conversation(
        id="warm-up", provider=config.provider, model=config.model
    )
    conversation.add_message(MessageRole.USER, QUESTION)
    agent_config = await held_agent(conversation, agent_slug, hand_over=False)
    runs_on = config.for_agent(agent_config)  # its deployment, else the pick
    provider, model = runs_on.provider, runs_on.model
    if provider not in LOCAL_PROVIDERS:
        return None
    setup = await ai._build_turn(conversation, agent_config, user_id=user_id)
    filename = re.sub(r"[^\w.-]", "_", model) + ".bin"

    engine = _engine(provider)
    # Only into an empty slot (just loaded, or loaded before the chat chose
    # it, 2026-11-29): one in use holds its own cache, maybe a
    # conversation's past the opening.
    if engine is not None and await engine.slot_tokens(model) == 0:
        try:
            await engine.slot("restore", model, filename)
        except Exception as exc:  # noqa: BLE001 - none saved yet: read it
            logger.info(f"Chat warm-up: no saved read restored ({exc})")

    # Streamed, with the server's progress (``return_progress``): the
    # read is said while it runs (``say_warming``), and how much of it was
    # not cached comes from the server's own count. Its extras replace the
    # model's own (a shallow merge), so they are sent whole, on the slot
    # that is saved.
    settings: dict[str, Any] = {"max_tokens": 1}
    if engine is not None:
        settings["extra_body"] = {**_server_extras(provider), "id_slot": 0}
    seen = watch_prefill()
    saying = asyncio.create_task(say_warming(model, seen))
    try:
        async with setup.agent.iter(
            build_user_content(setup.conversation_context, None),
            model_settings=settings,
        ) as run:
            async for node in run:
                if Agent.is_model_request_node(node):
                    async with node.stream(run.ctx) as stream:
                        async for _event in stream:
                            pass
                    break
    finally:
        saying.cancel()
        with suppress(asyncio.CancelledError):
            await saying  # cleared before the save: a turn waits on that
    # A server that says nothing of its read (Ollama): what it was sent.
    read = seen.total - seen.cache if seen.total else run.usage.input_tokens
    logger.info(f"Chat warm-up: {model} read {read} tokens")
    if engine is not None and read > _SAVE_PAST:
        try:
            await engine.slot("save", model, filename)
        except Exception as exc:  # noqa: BLE001 - kept in memory regardless
            logger.warning(f"Chat warm-up: the read was not saved ({exc})")
    return read
