"""The chat's opening, read into a local model ahead of the first question
(``chat.warm``)."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel
import pytest

from app.services.ai.domains.chat import warm
from app.services.ai.domains.llm.model_factory import _server_extras
from app.services.ai.domains.llm.waiting import Prefill, warming
from app.services.ai.models import AIProvider

MODEL = "inkling:q4"


class Engine:
    """llama.cpp, holding the model in memory or not; what it was asked."""

    def __init__(self, loaded: bool) -> None:
        self.loaded = loaded
        self.asked: list[tuple[str, str, str]] = []

    async def slot_tokens(self, model: str) -> int:
        return 36_000 if self.loaded else 0

    async def slot(self, action: str, model: str, filename: str) -> None:
        self.asked.append((action, model, filename))


def _ai(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cached: int,
    provider: str,
    engine: Any,
    heard: list[Prefill | None] | None = None,
) -> tuple[Any, list[dict[str, Any]]]:
    """A service whose turn's agent streams one token, the server having
    said it read 36,000 tokens of which ``cached`` were in the cache; the
    settings it was sent."""
    sent: list[dict[str, Any]] = []

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        sent.append(dict(info.model_settings or {}))
        if heard is not None:  # what a turn queued behind it would read
            heard.append(await warming(MODEL))
        yield "I"

    async def build_turn(conversation: Any, config: Any, **kwargs: Any) -> Any:
        model = FunctionModel(stream_function=stream)
        return SimpleNamespace(agent=Agent(model), conversation_context="Hello.")

    # What llama-server says of its read (``return_progress``, kept by
    # ``waiting.PrefillTee``), done by the time the token streams.
    said = Prefill(total=36_000, cache=cached, processed=36_000)
    monkeypatch.setattr(warm, "watch_prefill", lambda: said)

    async def held(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(model_id=None, provider=None)

    monkeypatch.setattr("app.services.ai.service.chat.held_agent", held)
    monkeypatch.setattr(warm, "_engine", lambda provider: engine)
    config = SimpleNamespace(provider=provider, model=MODEL)
    config.for_agent = lambda agent: config
    return SimpleNamespace(config=config, _build_turn=build_turn), sent


async def test_a_freshly_loaded_model_gets_the_saved_read_then_keeps_a_new_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = Engine(loaded=False)
    ai, sent = _ai(monkeypatch, cached=0, provider=AIProvider.LLAMACPP, engine=engine)

    assert await warm.warm_chat(ai, "finance-assistant", "0") == 36_000
    assert engine.asked == [
        ("restore", MODEL, "inkling_q4.bin"),
        ("save", MODEL, "inkling_q4.bin"),
    ]
    # One model call, one token long, on the slot that is saved, saying
    # how far it is through the read: the server's own extras, whole (a
    # per-run extra_body replaces the model's), with the slot.
    [one] = sent
    assert one["max_tokens"] == 1
    assert one["extra_body"]["id_slot"] == 0
    assert one["extra_body"]["return_progress"] is True
    assert one["extra_body"].keys() >= _server_extras(AIProvider.LLAMACPP).keys()


async def test_a_model_in_memory_keeps_its_cache_and_a_warm_read_is_not_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its slot may hold a conversation past the opening: not replaced."""
    engine = Engine(loaded=True)
    ai, _ = _ai(monkeypatch, cached=35_990, provider=AIProvider.LLAMACPP, engine=engine)

    assert await warm.warm_chat(ai, "finance-assistant", "0") == 10
    assert engine.asked == []


async def test_a_hosted_model_is_not_warmed(monkeypatch: pytest.MonkeyPatch) -> None:
    ai, sent = _ai(monkeypatch, cached=0, provider=AIProvider.OPENAI, engine=None)

    assert await warm.warm_chat(ai, "finance-assistant", "0") is None
    assert sent == []


def _queue(monkeypatch: pytest.MonkeyPatch, runs_on: tuple[str, str]) -> list[str]:
    """The job ids the warm-up queues, the chat's agent running on
    ``runs_on`` (provider, model) while the .env names another model; arq
    refusing an id already queued."""
    from app.components.worker import pools
    from app.core.config import settings

    ids: list[str] = []

    async def enqueue(task: str, queue: str, *args: Any, **kwargs: Any) -> Any:
        if kwargs["_job_id"] in ids:
            raise RuntimeError("arq refused to enqueue")
        ids.append(kwargs["_job_id"])

    async def chat_runs_on() -> tuple[str, str]:
        return runs_on

    monkeypatch.setattr(pools, "enqueue_task", enqueue)
    monkeypatch.setattr(warm, "_target", ("finance-assistant", "0"))
    monkeypatch.setattr(warm, "chat_runs_on", chat_runs_on)
    monkeypatch.setattr(settings, "AI_MODEL", "llama3.2:3b")
    return ids


async def test_the_warm_up_is_keyed_on_the_model_the_chat_runs_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not the .env model: the chat runs on its agent's deployment or the
    model picked, and a job keyed on another let two warm-ups share one
    slot (2026-11-29)."""
    ids = _queue(monkeypatch, (AIProvider.LLAMACPP, MODEL))

    await warm.enqueue_warm()
    assert ids == [warm.WARM_JOB + MODEL]


async def test_loading_the_chats_model_warms_it_and_another_model_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.components.inference import engine as engine_module

    ids = _queue(monkeypatch, (AIProvider.LLAMACPP, MODEL))

    await engine_module._warm_if_chatting_on("llama3.2:3b")
    await engine_module._warm_if_chatting_on(MODEL)
    assert ids == [warm.WARM_JOB + MODEL]


async def test_a_chat_whose_model_cannot_be_read_queues_nothing_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never fails its caller (a model switch, startup): the database
    refusing the read failed the switch (2026-11-29)."""
    ids = _queue(monkeypatch, (AIProvider.LLAMACPP, MODEL))

    async def unreadable() -> tuple[str, str]:
        raise RuntimeError("no database today")

    monkeypatch.setattr(warm, "chat_runs_on", unreadable)

    await warm.enqueue_warm()
    assert ids == []


async def test_a_chat_on_a_hosted_model_queues_no_warm_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = _queue(monkeypatch, (AIProvider.OPENAI, "gpt-6-luna"))

    await warm.enqueue_warm()
    assert ids == []


async def test_a_server_that_says_nothing_of_its_read_counts_the_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ollama sends no progress: its read was logged as 0 tokens. It is
    sent nothing llama-server alone reads."""
    ai, sent = _ai(monkeypatch, cached=0, provider=AIProvider.OLLAMA, engine=None)
    monkeypatch.setattr(warm, "watch_prefill", Prefill)

    assert (await warm.warm_chat(ai, "finance-assistant", "0") or 0) > 0
    assert sent == [{"max_tokens": 1}]


async def test_the_read_is_said_while_it_runs_and_cleared_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In the worker no one watches: a turn queued behind it and the
    Overseer's row read how far it is (``waiting.warming``)."""
    heard: list[Prefill | None] = []
    ai, _ = _ai(
        monkeypatch,
        cached=0,
        provider=AIProvider.LLAMACPP,
        engine=Engine(loaded=False),
        heard=heard,
    )
    await warm.warm_chat(ai, "finance-assistant", "0")

    [during] = heard
    assert during is not None and during.total == 36_000
    assert await warming(MODEL) is None


async def test_a_model_has_one_warm_up_queued_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A restart and a switch, or two quick switches: the second waited on
    the one slot behind the first, and the first question behind both
    (2026-11-29). One job id per model; arq refuses a second."""
    ids = _queue(monkeypatch, (AIProvider.LLAMACPP, MODEL))

    await warm.enqueue_warm()
    await warm.enqueue_warm(loaded=MODEL)
    monkeypatch.setattr(
        warm, "chat_runs_on", _runs_on((AIProvider.LLAMACPP, "glimmer:30b"))
    )
    await warm.enqueue_warm()

    assert ids == [warm.WARM_JOB + MODEL, warm.WARM_JOB + "glimmer:30b"]


def _runs_on(run: tuple[str, str]) -> Any:
    async def chat_runs_on() -> tuple[str, str]:
        return run

    return chat_runs_on


def test_a_warm_up_keeps_its_result_a_second_so_its_id_frees() -> None:
    """arq refuses an id whose result it still keeps (an hour by default):
    the next switch to that model would not be warmed. Kept for none, task
    history read a timed-out warm-up as completed (2026-12-07)."""
    from app.components.worker.queues.system import WorkerSettings

    [task] = [
        f
        for f in WorkerSettings.functions
        if getattr(f, "name", None) == "warm_chat_task"
    ]
    assert task.keep_result_s == 1
