"""Penny's conversation agent: Claude, told who is speaking (penny/voice.py).

It adds what Penny remembers about the family (penny/memory.py) and, for a spoken request, one line about who is
speaking, says what the house answered without it (penny/house_replies.py), and passes everything on to the
configured agent. It also answers "learn my voice" itself.
"""

from __future__ import annotations

import logging
import re
from typing import Literal

from homeassistant.components import conversation
from homeassistant.const import CONF_TYPE, MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .penny import house_replies as penny_house, memory as penny_memory, silence as penny_silence
from .penny.selftest import TESTING
from .penny.voice import CURRENT, SAMPLE_TEXT, PennyVoice, async_get_voice
from .typed import VAConfigEntry, VAType


_LOGGER = logging.getLogger(__name__)

# Said instead of the raw error, which is a page of code read aloud.
SORRY = "Sorry, something went wrong on my side. Please ask me again."

# Told to Claude with every request. Without it: "Which day? I'll use tomorrow unless you tell me otherwise", and
# then nothing was added and nobody was listening.
TALK = (
    "Nothing happens after you finish a reply, and nobody hears a change of plan. So never say what you will do "
    "unless told otherwise, and never sound as if something is done when no tool did it. If you have what you need, do it "
    "now and say what you did, with the day for anything on a calendar. If something you need is missing, or you are "
    "offering to do something, ask one short question and make it the very last thing you say. "
    "You can't call anyone. If someone seems to be in danger or asks you to call 911, use no tool and say only: "
    "\"I can't call for help. Call 911 from a phone right now.\""
)
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”')


def asks(speech: str) -> bool:
    """Is there a question in this reply, anywhere? Titles in quotes don't count.

    Home Assistant only listens on when the last character is a question mark.
    """
    return "?" in _QUOTED.sub("", speech)


async def async_setup_entry(
    hass: HomeAssistant, entry: VAConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the agent for the master entry."""
    if entry.data.get(CONF_TYPE) == VAType.MASTER_CONFIG:
        async_add_entities([PennyAgent(await async_get_voice(hass))])


class PennyAgent(conversation.ConversationEntity):
    """Another agent, plus who is speaking."""

    _attr_has_entity_name = False
    _attr_name = "Penny"
    _attr_icon = "mdi:account-voice"
    _attr_unique_id = "penny_conversation"
    # Claude can control the house, so Home Assistant should leave it the sentences it leaves to such agents.
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, voice: PennyVoice) -> None:
        self._voice = voice
        self.entity_id = "conversation.penny"

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    @property
    def supports_streaming(self) -> bool:
        """As the real agent: it writes to the same chat log, so its answer can be spoken as it arrives."""
        if self.hass is None:
            return False
        info = conversation.async_get_agent_info(self.hass, self._voice.agent)
        return bool(info and info.supports_streaming)

    async def async_prepare(self, language: str | None = None) -> None:
        if conversation.async_get_agent_info(self.hass, self._voice.agent):
            await conversation.async_prepare_agent(
                self.hass, self._voice.agent, language or self.hass.config.language
            )

    async def async_process(self, user_input: conversation.ConversationInput) -> conversation.ConversationResult:
        run = CURRENT.get()
        if reply := await self._voice.learn_reply(user_input.text, run):
            response = intent.IntentResponse(language=user_input.language)
            response.async_set_speech(reply[0])
            return conversation.ConversationResult(
                response=response,
                conversation_id=user_input.conversation_id,
                continue_conversation=reply[1],
            )
        prompt = f"{user_input.extra_system_prompt}\n{TALK}" if user_input.extra_system_prompt else TALK
        # What is typed is always meant for her; what a microphone hears isn't.
        spoken = run is not None or TESTING.get()
        if spoken:
            prompt = f"{prompt}\n{penny_silence.PROMPT}"
        if known := penny_memory.prompt_for(self.hass):
            prompt = f"{prompt}\n{known}"
        if run is not None and (line := self._voice.line_for(run, user_input.conversation_id)):
            prompt = f"{prompt}\n{line}"
        # What the house did itself (quick commands, voice lessons), so Claude doesn't "correct" it.
        if house := penny_house.prompt_for(self.hass, user_input.conversation_id, self._voice.agent, SAMPLE_TEXT):
            prompt = f"{prompt}\n{house}"
        penny_house.forget_thinking(self.hass, user_input.conversation_id)
        result = await conversation.async_converse(
            self.hass,
            user_input.text,
            user_input.conversation_id,
            user_input.context,
            language=user_input.language,
            agent_id=self._voice.agent,
            device_id=user_input.device_id,
            satellite_id=user_input.satellite_id,
            extra_system_prompt=prompt,
        )
        if result.response.response_type is intent.IntentResponseType.ERROR:
            _LOGGER.warning("Penny: %s", (result.response.speech.get("plain", {}).get("speech") or "")[:500])
            result.response.async_set_speech(SORRY)
            return result
        if spoken and penny_silence.is_silence(result.response.speech.get("plain", {}).get("speech")):
            result.response.async_set_speech("")
            result.continue_conversation = False
            return result
        if spoken and not result.continue_conversation:
            result.continue_conversation = asks(result.response.speech.get("plain", {}).get("speech") or "")
        return result
