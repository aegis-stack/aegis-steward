"""The guard that keeps the suite, and so the app, off the internet
(``_offline``), and what of the app only a file can say about it."""

from pathlib import Path
import socket

import httpx
import pytest

from app.components.backend.middleware.security_headers import policy
from app.services.ai.domains.voice.models import DEFAULT_STT_MODELS, STTProvider
from tests._compose import load_compose
from tests._offline import outside, refused


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "::1", "10.0.0.5", "169.254.169.254", "localhost", "redis", None]
    + ["host.docker.internal", "shop.example", b"nowhere.invalid"],
)
def test_this_machine_and_reserved_names_are_not_outside(host: object) -> None:
    assert not outside(host)


@pytest.mark.parametrize("host", ["huggingface.co", b"google.com", "8.8.8.8"])
def test_the_internet_is_outside(host: object) -> None:
    assert outside(host)


async def test_an_outside_request_is_refused_and_noted() -> None:
    with refused() as asked:
        async with httpx.AsyncClient() as client:
            with pytest.raises(httpx.ConnectError):
                await client.get("https://huggingface.co/")
        with socket.socket() as raw, pytest.raises(OSError, match="offline"):
            raw.connect(("8.8.8.8", 53))
    assert asked == ["huggingface.co", "8.8.8.8"]


def test_a_page_may_load_nothing_from_outside() -> None:
    """The browser holds a page to its policy: with no outside host in it,
    no font, script, style or image can come from one. Not the pages it
    leaves alone (``UNPOLICED``): the Flet dashboard and the API docs load
    theirs from a CDN, and draw nothing with no network."""
    loads = [
        source
        for rule in policy().split("; ")
        for source in rule.split()[1:]
        if not rule.startswith("form-action") and "." in source
    ]
    assert loads == []


def test_an_image_built_here_starts_without_building_again() -> None:
    """``pull_policy: build`` builds at every ``up``, from the network."""
    services = load_compose("docker-compose.yml")["services"]
    assert [n for n, s in services.items() if s.get("pull_policy") == "build"] == []


def test_the_hearing_default_is_the_model_its_server_holds() -> None:
    """Named otherwise, the server went to download another at the first
    word, and with no network a call heard nothing."""
    hearing = load_compose("docker-compose.yml")["services"]["hearing"]
    holds = hearing["environment"]["PARAKEET_DEFAULT_MODEL"]
    assert DEFAULT_STT_MODELS[STTProvider.HEARING_SERVER] == holds


@pytest.mark.parametrize(
    "off", ["ORT_DISABLE_TELEMETRY=1", "PYDANTIC_AI_NO_VERSION_CHECK=1"]
)
def test_the_image_turns_off_what_reports_home(off: str) -> None:
    assert off in (Path(__file__).parents[1] / "Dockerfile").read_text()
