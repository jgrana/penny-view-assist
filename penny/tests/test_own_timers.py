"""Home Assistant's timer commands from the wall become Penny's timers."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from homeassistant.helpers import intent

SRC = Path(__file__).parents[2] / "custom_components/view_assist/penny/own_timers.py"
spec = importlib.util.spec_from_file_location("own_timers", SRC)
ot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ot)


def _v(**kw):
    return {k: {"value": v} for k, v in kw.items()}


def test_what_was_said():
    assert ot.request("HassStartTimer", _v(minutes=7.0, name="chicken Nuggets")) == {"do": "set", "duration": "7 minutes", "name": "chicken Nuggets"}
    assert ot.request("HassStartTimer", _v(hours=1, minutes=30)) == {"do": "set", "duration": "1 hours 30 minutes"}
    assert ot.request("HassCancelAllTimers", _v(name="x")) == {"do": "cancel"}
    assert ot.request("HassTimerStatus", {}) == {"do": "left"}


@pytest.mark.parametrize(("device", "slots", "ours"), [
    ("wall", _v(minutes=7), True), ("phone", _v(minutes=7), False), (None, _v(minutes=7), False),
    ("wall", _v(minutes=7, conversation_command="turn off the lights"), False),
])
async def test_only_the_wall(monkeypatch, device, slots, ours):
    monkeypatch.setattr(ot.er, "async_get", lambda _h: SimpleNamespace(async_get=lambda _e: SimpleNamespace(device_id="wall")))
    original = SimpleNamespace(intent_type="HassStartTimer", description="", platforms=None, slot_schema={}, async_handle=AsyncMock(return_value="theirs"))
    hass = MagicMock()
    hass.services.async_call = AsyncMock(return_value={"say": "Timer set for 7 minutes."})
    obj = intent.Intent(hass, "test", "HassStartTimer", slots, None, MagicMock(), "en", device_id=device)
    out = await ot.WallTimer(original).async_handle(obj)
    if ours:
        assert out.speech["plain"]["speech"] == "Timer set for 7 minutes."
        original.async_handle.assert_not_called()
    else:
        assert out == "theirs"
        hass.services.async_call.assert_not_called()
