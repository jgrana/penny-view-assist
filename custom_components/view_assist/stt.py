"""Penny speech to text: Home Assistant Cloud's words, plus whose voice it was (penny/voice.py).

The audio goes to the configured speech-to-text entity unchanged. Only the View Assist master entry sets
this up. If the voice can't be recognized for any reason, the words still come through.
"""

from __future__ import annotations

from collections.abc import AsyncIterable

from homeassistant.components import stt
from homeassistant.const import CONF_TYPE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .penny.voice import CURRENT, SAMPLE_TEXT, PennyVoice, async_get_voice
from .typed import VAConfigEntry, VAType


async def async_setup_entry(
    hass: HomeAssistant, entry: VAConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up speech to text for the master entry."""
    if entry.data.get(CONF_TYPE) == VAType.MASTER_CONFIG:
        async_add_entities([PennySpeechToText(await async_get_voice(hass))])


class PennySpeechToText(stt.SpeechToTextEntity):
    """Another speech-to-text entity, with a copy of the audio for voice recognition."""

    _attr_has_entity_name = False
    _attr_name = "Penny"
    _attr_icon = "mdi:account-voice"
    _attr_unique_id = "penny_speech_to_text"

    def __init__(self, voice: PennyVoice) -> None:
        self._voice = voice
        self.entity_id = "stt.penny"

    def _target(self) -> stt.SpeechToTextEntity | None:
        return stt.async_get_speech_to_text_entity(self.hass, self._voice.stt_entity) if self.hass else None

    @property
    def supported_languages(self) -> list[str]:
        target = self._target()
        return target.supported_languages if target else []

    @property
    def supported_formats(self) -> list[stt.AudioFormats]:
        return [stt.AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[stt.AudioCodecs]:
        return [stt.AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[stt.AudioBitRates]:
        return [stt.AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[stt.AudioSampleRates]:
        return [stt.AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[stt.AudioChannels]:
        return [stt.AudioChannels.CHANNEL_MONO]

    @callback
    def async_get_audio_processing(self, metadata: stt.SpeechMetadata) -> stt.SpeechAudioProcessing:
        """What the real speech-to-text wants, for example whether it finds the end of speech itself."""
        if target := self._target():
            return target.async_get_audio_processing(metadata)
        return super().async_get_audio_processing(metadata)

    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> stt.SpeechResult:
        CURRENT.set(None)  # nothing from an earlier request may leak into this one
        target = self._target()
        if target is None:
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        listener = self._voice.listen()
        try:
            result = await target.internal_async_process_audio_stream(metadata, listener.copy(stream))
        except BaseException:
            listener.cancel()
            raise
        if not listener.wake and (result.result != stt.SpeechResultState.SUCCESS or not (result.text or "").strip()):
            listener.cancel()
            return result
        run = await listener.result(result.text or "")
        CURRENT.set(run)
        self._voice.note(run)
        if run.sample is not None:
            return stt.SpeechResult(SAMPLE_TEXT, stt.SpeechResultState.SUCCESS)
        return result
