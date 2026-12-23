"""Show Claude's spoken answers on the Penny wall screen.

Home Assistant keeps a chat log for every conversation and lets integrations
subscribe to it. When an LLM agent (Claude) adds a reply while one of View
Assist's voice satellites is mid-conversation, we fire the `penny_answer` event;
the wall (penny_cards.js) shows it as a small speech bubble under Penny's corner pill.

Replies from Home Assistant's own sentence handling are skipped: those already
have their own cards (weather, agenda, lists, timers). With "prefer local handling"
the chat log still credits those replies to the pipeline's agent (Claude), so we also
skip any reply that arrives right after one of our automations opened a popup.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any

from homeassistant.const import CONF_TYPE
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..typed import VAConfigEntry, VAType
from .silence import is_silence

_LOGGER = logging.getLogger(__name__)

POPUP_SCRIPT = "script.penny_popup"
ANSWER_EVENT = "penny_answer"
LOCAL_AGENTS = ("conversation.home_assistant", "homeassistant")
BUSY_STATES = ("listening", "processing", "responding")
RECENT_POPUP = timedelta(seconds=12)


def _satellites(hass: HomeAssistant) -> list[str]:
    """Voice satellites (mic devices) of View Assist device entries."""
    mics = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.data.get(CONF_TYPE) == VAType.MASTER_CONFIG:
            continue
        runtime = getattr(entry, "runtime_data", None)
        mic = getattr(getattr(runtime, "core", None), "mic_device", None)
        if mic:
            mics.append(mic)
    return mics


def _clean(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # markdown links
    return text.strip()


@callback
def async_setup(hass: HomeAssistant, entry: VAConfigEntry) -> None:
    """Subscribe to chat logs."""
    try:
        from homeassistant.components.conversation.chat_log import (  # noqa: PLC0415
            async_subscribe_chat_logs,
        )
        from homeassistant.components.conversation.const import (  # noqa: PLC0415
            ChatLogEventType,
        )
    except ImportError:
        _LOGGER.warning("Penny answers: this Home Assistant has no chat log subscriptions")
        return

    questions: dict[str, str] = {}
    ours = {"at": None}  # when this module last opened a popup

    def _other_popup_just_opened() -> bool:
        st = hass.states.get(POPUP_SCRIPT)
        last = st and st.attributes.get("last_triggered")
        if not last:
            return False
        last = dt_util.as_utc(last) if hasattr(last, "tzinfo") else dt_util.parse_datetime(str(last))
        if not last or dt_util.utcnow() - last > RECENT_POPUP:
            return False
        # Our own previous answer card doesn't count
        return not (ours["at"] and abs((last - ours["at"]).total_seconds()) < 2)

    @callback
    def _on_chat_log(conversation_id: str, event_type: Any, data: dict[str, Any]) -> None:
        if event_type == ChatLogEventType.DELETED:
            questions.pop(conversation_id, None)
            return
        if event_type == ChatLogEventType.CREATED:
            # The first question comes with the new chat log, not as an event of its own.
            for first in (data.get("chat_log") or {}).get("content") or []:
                if first.get("role") == "user" and first.get("content"):
                    questions[conversation_id] = str(first["content"])
            return
        if event_type != ChatLogEventType.CONTENT_ADDED:
            return
        content = data.get("content") or {}
        role = content.get("role")
        if role == "user":
            if content.get("content"):
                questions[conversation_id] = str(content["content"])
            return
        if role != "assistant":
            return
        text = content.get("content")
        agent_id = content.get("agent_id") or ""
        if not text or content.get("tool_calls") or agent_id in LOCAL_AGENTS or is_silence(str(text)):
            return
        # Background work (research plans, the nightly memory review) uses AI tasks: notes to itself, not answers.
        if agent_id.startswith("ai_task."):
            return
        # Only when a wall satellite is the one talking, not the phone app or a test.
        if not any(
            (st := hass.states.get(mic)) and st.state in BUSY_STATES
            for mic in _satellites(hass)
        ):
            return

        if _other_popup_just_opened():
            _LOGGER.debug("Penny answers: an automation already showed a card; skipping")
            return

        answer = _clean(str(text))
        seconds = min(45, max(8, 6 + len(answer) // 18))
        data: dict[str, Any] = {"answer": answer, "seconds": seconds, "conversation_id": conversation_id}
        if question := questions.get(conversation_id):
            data["question"] = question
        _LOGGER.debug("Penny answers: showing %s chars for %s", len(answer), agent_id)
        # The wall shows this as a small speech bubble under Penny's corner pill
        # (penny_cards.js "answer bubble"), not as a popup.
        hass.bus.async_fire(ANSWER_EVENT, data)

    entry.async_on_unload(async_subscribe_chat_logs(hass, _on_chat_log))
    _LOGGER.debug("Penny answers: listening to chat logs")
