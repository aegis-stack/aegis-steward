"""Money reaches the model in dollars as well as cents (#291).

Her tools keep integer cents (scripts, cards and proposals compute with
them), and a live call's model read an unlabelled 297614 as dollars and
put a -149203 cents net at -$149. So what a run_code result hands the
model carries each ``*_cents`` figure's dollars beside it, ready to say.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.messages import ToolCallPart, ToolReturn
from pydantic_ai.tools import ToolDefinition
import pytest

from app.services.ai.domains.chat.agent_loader import _tool_output_limits


async def _returned(tool: str, result: Any) -> Any:
    """``result`` as a code-mode agent's hook hands it on from ``tool``."""
    return await _tool_output_limits(code_mode=True).after_tool_execute(
        None,
        call=ToolCallPart(tool_name=tool, args={}, tool_call_id="c1"),
        tool_def=ToolDefinition(name=tool),
        args={},
        result=result,
    )


class TestTheModelSeesDollars:
    @pytest.mark.asyncio
    async def test_a_run_code_result_carries_dollars(self) -> None:
        returned = ToolReturn(return_value={"limits": [{"spent_cents": 88_202}]})

        out = await _returned("run_code", returned)

        value = out.return_value if isinstance(out, ToolReturn) else out
        assert value["limits"][0]["spent_usd"] == "$882.02"

    @pytest.mark.asyncio
    async def test_a_tools_return_is_not_this_hooks(self) -> None:
        """A tool's return carries its dollars from ``resolve_tools``
        already (test_tool_registry.py, #460); in either mode this hook
        dollars run_code's result alone, so nothing is walked twice."""
        hook = _tool_output_limits(code_mode=False).after_tool_execute
        assert await hook(
            None,
            call=ToolCallPart(tool_name="budget", args={}, tool_call_id="c1"),
            tool_def=ToolDefinition(name="budget"),
            args={},
            result={"spent_cents": 88_202},
        ) == {"spent_cents": 88_202}
        assert await _returned("budget", {"spent_cents": 88_202}) == {
            "spent_cents": 88_202
        }
