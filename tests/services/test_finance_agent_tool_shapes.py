"""What the finance tools say they return (``schemas.agent_tools``)."""

import inspect
from typing import get_type_hints, is_typeddict

from app.services.finance.schemas import agent_tools


def test_every_cents_figure_declares_its_dollars() -> None:
    """A tool's ``*_cents`` figure reaches her with its ``*_usd`` beside it
    (``with_dollars``), so she reads the dollars. A shape that left them
    out failed her script's type check on ``summary["spending_usd"]``, and
    she ran it again - twice in four turns."""
    missing = [
        f"{name}.{key}"
        for name, shape in inspect.getmembers(agent_tools, is_typeddict)
        for key in get_type_hints(shape)
        if key.endswith("_cents")
        and key.removesuffix("_cents") + "_usd" not in get_type_hints(shape)
    ]

    assert not missing, missing
