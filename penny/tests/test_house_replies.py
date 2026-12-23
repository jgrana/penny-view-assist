"""Claude's saved thinking must not travel to the next request: its system prompt has changed by then."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from homeassistant.components.anthropic.entity import ContentDetails, _convert_content
from homeassistant.components.conversation import AssistantContent, UserContent, chat_log as ha
from homeassistant.helpers import llm

SRC = Path(__file__).parents[2] / "custom_components/view_assist/penny/house_replies.py"
CLAUDE = "conversation.claude_conversation"


@pytest.fixture(name="house")
def _house():
    # Only `..const` is needed from the integration: load the module on its own.
    code = SRC.read_text().replace("from ..const import DOMAIN", 'DOMAIN = "view_assist"')
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("house_replies", loader=None))
    exec(compile(code, str(SRC), "exec"), module.__dict__)  # noqa: S102
    return module


def _history():
    call = llm.ToolInput(tool_name="look", tool_args={}, id="t1")
    return [
        UserContent(content="Weather tomorrow."),
        AssistantContent(agent_id=CLAUDE, thinking_content="Hm", tool_calls=[call], native=ContentDetails(thinking_signature="abc")),
        ha.ToolResultContent(agent_id=CLAUDE, tool_call_id="t1", tool_name="look", result=llm.ToolResult(data={"high": 59})),
        AssistantContent(agent_id=CLAUDE, content="Cloudy, 59.", native=ContentDetails(thinking_signature="def", redacted_thinking="x")),
        AssistantContent(agent_id=CLAUDE, thinking_content="Only thinking", native=ContentDetails(thinking_signature="ghi")),
        UserContent(content="Make a sticky note."),
    ]


def _blocks(content):
    messages = _convert_content(content)[0]
    return [b["type"] if isinstance(b, dict) else b for m in messages if isinstance(m["content"], list) for b in m["content"]], messages


def test_thinking_goes_everything_else_stays(house):
    assert "thinking" in _blocks(_history())[0]  # what was sent before the fix
    kinds, messages = _blocks(house.without_thinking(_history()))
    assert "thinking" not in kinds and "redacted_thinking" not in kinds
    assert "tool_use" in kinds and "tool_result" in kinds and "Cloudy, 59." in str(messages)
    assert all(m["content"] for m in messages)


def test_the_log_itself_is_changed(house):
    log = SimpleNamespace(conversation_id="c", content=_history(), turn_start=5)
    house.forget_thinking(SimpleNamespace(data={ha.DATA_CHAT_LOGS: {"c": log}}), "c")
    assert len(log.content) == 5 and log.turn_start == 4
    assert log.content[-1].content == "Make a sticky note."
    house.forget_thinking(SimpleNamespace(data={}), None)
