"""Penny: every timer is a timer the wall can show.

Home Assistant has timers of its own ("7 minute timer for the chicken" answered by its built-in sentences). They live in the
satellite only: the wall doesn't show them, "how long is left" doesn't know them, and a restart loses them. So when one of its
timer commands comes from the wall, `script.penny_timers` does the work instead and says what really happened. Commands from
other devices, and "in ten minutes turn off the light", stay Home Assistant's.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er, intent

_LOGGER = logging.getLogger(__name__)

SATELLITE = "assist_satellite.penny_assist_satellite"
SCRIPT = "penny_timers"
DO = {
    "HassStartTimer": "set",
    "HassIncreaseTimer": "add",
    "HassCancelTimer": "cancel",
    "HassCancelAllTimers": "cancel",
    "HassTimerStatus": "left",
}
CANNOT = {
    "HassDecreaseTimer": "I can't take time off a timer. Cancel it and set a new one.",
    "HassPauseTimer": "I can't pause a timer, only cancel it.",
    "HassUnpauseTimer": "I can't pause a timer, only cancel it.",
}


def request(intent_type: str, slots: dict[str, Any]) -> dict[str, str]:
    """What to ask the script for: do, and the length and name that were said."""
    out = {"do": DO[intent_type]}
    if out["do"] in ("set", "add"):
        parts = [(int((slots.get(u) or {}).get("value") or 0), u) for u in ("hours", "minutes", "seconds")]
        out["duration"] = " ".join(f"{n} {u}" for n, u in parts if n)
    if out["do"] != "cancel" or intent_type == "HassCancelTimer":
        if name := str((slots.get("name") or {}).get("value") or "").strip():
            out["name"] = name
    return out


class WallTimer(intent.IntentHandler):
    """Stands in front of one of Home Assistant's timer commands."""

    def __init__(self, original: intent.IntentHandler) -> None:
        """Keep the original for everybody but the wall."""
        self.original = original
        self.intent_type = original.intent_type
        self.description = original.description
        self.platforms = original.platforms

    @property
    def slot_schema(self) -> Any:
        """The same words as the original."""
        return self.original.slot_schema

    def _from_wall(self, obj: intent.Intent) -> bool:
        entry = er.async_get(obj.hass).async_get(SATELLITE)
        return bool(entry and entry.device_id and obj.device_id == entry.device_id)

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Set, add, cancel or tell with Penny's timers."""
        hass = intent_obj.hass
        slots = intent_obj.slots
        if "conversation_command" in slots or not self._from_wall(intent_obj) or not hass.services.has_service("script", SCRIPT):
            return await self.original.async_handle(intent_obj)
        response = intent_obj.create_response()
        if self.intent_type in CANNOT:
            response.async_set_speech(CANNOT[self.intent_type])
            return response
        result = await hass.services.async_call(
            "script", SCRIPT, request(self.intent_type, slots), blocking=True, context=intent_obj.context, return_response=True)
        response.async_set_speech(str((result or {}).get("say") or "I couldn't do that. Check the timers on the wall."))
        return response


@callback
def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Put Penny's timers in front of Home Assistant's own."""
    handlers = hass.data.get(intent.DATA_KEY) or {}
    ours = []
    for name in (*DO, *CANNOT):
        original = handlers.get(name)
        if original is None or isinstance(original, WallTimer):
            continue
        handlers[name] = WallTimer(original)
        ours.append(name)
    if not ours:
        _LOGGER.debug("Penny timers: nothing to stand in front of")

    @callback
    def cleanup() -> None:
        for name in ours:
            if isinstance(handler := handlers.get(name), WallTimer):
                handlers[name] = handler.original

    entry.async_on_unload(cleanup)
