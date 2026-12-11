"""What fits the chosen voice in the profile editor (``design``): the
models that say it, each with its facts as one line, why a model that
takes none of her delivery leaves it off (and which would take it), and
the steps the editor walks (no Model step where one model alone says it).
"""

from typing import Any

from app.core import speech_server
from app.core.cache import get_cache
from app.core.config import settings as app_settings
from app.core.formatting import format_bytes
from app.services.ai.domains.voice import call_setup
from app.services.ai.domains.voice.catalog import (
    get_tts_models,
    get_tts_provider,
    speed_span,
)
from app.services.ai.domains.voice.delivery import IGNORES, TAKES
from app.services.ai.domains.voice.models import TTSProvider, VoiceInfo, server_url
from app.services.ai.domains.voice.overview import Frozen

# The Model step only where there is a choice (``steps_for``).
STEPS = {"voice": "Voice", "model": "Model", "delivery": "Delivery", "review": "Review"}


class ModelChoice(Frozen):
    """A model that says the chosen voice, whether it follows delivery
    instructions (the style and fine-tuning do nothing without), and its
    facts as one line: delivery, speed, a minute's cost, and on a server
    that says so, its size on disk or that it downloads first."""

    id: str
    name: str
    instructions: bool
    facts: str


async def models(spoken: VoiceInfo | None) -> list[ModelChoice]:
    """The models that say ``spoken``, each with its facts; a minute's cost
    read once a model, and its server asked once what it holds on disk."""
    if spoken is None:
        return []
    fitting = [m for m in get_tts_models() if m.id in spoken.model_ids]
    provider = get_tts_provider(spoken.provider_id)
    local = bool(provider and provider.is_local)
    costs = await call_setup.minutes({m.id: local for m in fitting})
    held = await _held(spoken.provider_id)

    def disk(model_id: str) -> list[str]:
        if held is None:
            return []
        size = held.get(model_id)
        return [
            f"{format_bytes(size)}, downloaded" if size else "downloads on first use"
        ]

    return [
        ModelChoice(
            id=m.id,
            name=m.name,
            instructions=bool(m.steers),
            facts=" · ".join(
                [
                    TAKES if m.steers else IGNORES,
                    speed_span(m.id),
                    costs[m.id],
                    *disk(m.id),
                ]
            ),
        )
        for m in fitting
    ]


# Kept a minute: what a server holds on disk changes as a model downloads,
# and a server that cannot say is not asked again on every redraw.
HELD_KEY, HELD_SECONDS, _NOT_HELD = "voice:held:", 60, ()


async def _held(provider: str) -> dict[str, int] | None:
    """What ``provider``'s server holds on disk (``speech_server.cached``),
    for the one server that says (mlx-audio, through our wrapper); None
    where it cannot."""
    url = server_url(provider, app_settings)
    if provider != TTSProvider.MLX_AUDIO or not url:
        return None

    async def ask() -> Any:
        return await speech_server.cached(url) or _NOT_HELD

    kept = await get_cache().read_through(f"{HELD_KEY}{url}", ask, HELD_SECONDS)
    return None if kept == _NOT_HELD else kept


def steps_for(models: list[ModelChoice]) -> dict[str, str]:
    """The editor's steps: a voice one model alone says is spoken on it
    unasked, so its Model step is left out."""
    if len(models) > 1:
        return STEPS
    return {key: label for key, label in STEPS.items() if key != "model"}


def ignores(model: str, models: list[ModelChoice]) -> str:
    """Why the delivery is not taken on ``model``, and which of ``models``
    (those that say the voice) would take it; "" where it is taken."""
    on = next((m for m in models if m.id == model), None)
    if on is None or on.instructions:
        return ""
    follow = [m.name for m in models if m.instructions]
    if follow:
        return f"{on.name} {IGNORES}: pick {' or '.join(follow)} to use these"
    return f"{on.name} {IGNORES}, and no model that says this voice follows it"
