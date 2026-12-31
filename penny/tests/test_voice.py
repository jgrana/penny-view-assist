"""Tests for penny/voice.py, stt.py and conversation.py: Home Assistant's real voice pipeline, end to end.

    pip install homeassistant pytest pytest-asyncio hassil home-assistant-intents gazetteer-matcher \
        mutagen pymicro-vad pyspeex-noise aiohttp   # Python 3.14
    pytest -c penny/tests/pytest.ini penny/tests

Faked: the speech-to-text service, the LLM agent and the Penny Voice ID app. In the audio of these tests the
first byte says who is speaking.
"""

import asyncio
import base64
import enum
import importlib.util
import json
import logging
import sys
import types
from pathlib import Path

import aiohttp
import numpy as np
import pytest
from aiohttp import web
from homeassistant import bootstrap, loader
from homeassistant.components import conversation, stt
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import Context, CoreState, HomeAssistant, callback
from homeassistant.helpers import intent
from homeassistant.setup import async_setup_component

ROOT = Path(__file__).parents[2] / "custom_components" / "view_assist"


def _load():
    """Load the modules without View Assist's own (much larger) package setup."""
    for name, path in (("pv", ROOT), ("pv.penny", ROOT / "penny")):
        pkg = types.ModuleType(name)
        pkg.__path__ = [str(path)]
        sys.modules[name] = pkg
    const, typed = types.ModuleType("pv.const"), types.ModuleType("pv.typed")
    const.DOMAIN = "view_assist"
    typed.VAConfigEntry = object
    typed.VAType = enum.StrEnum("VAType", {"MASTER_CONFIG": "master_config"})
    sys.modules |= {"pv.const": const, "pv.typed": typed}
    mods = []
    for name, file in (("pv.penny.voice", "penny/voice.py"), ("pv.stt", "stt.py"), ("pv.conversation", "conversation.py"),
                       ("pv.penny.conversation_log", "penny/conversation_log.py"), ("pv.penny.answers", "penny/answers.py")):
        spec = importlib.util.spec_from_file_location(name, ROOT / file)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        mods.append(mod)
    return mods


voice, penny_stt, penny_conversation, conversation_log, answers = _load()

JOHN, STEPH, GUEST, SHORT, LIKE_JOHN = b"J", b"S", b"G", b"x", b"j"


class FakeApp:
    """The Penny Voice ID app: same addresses and answers, no voice model."""

    def __init__(self):
        self.samples, self.delay, self.broken, self.asked = {}, 0, False, 0

    async def start(self):
        app = web.Application(client_max_size=10**7)
        app.router.add_get("/api/info", self.info)
        app.router.add_post("/api/identify", self.identify)
        app.router.add_put("/api/speakers/{id}", self.put)
        app.router.add_post("/api/speakers/{id}/samples", self.add)
        app.router.add_delete("/api/speakers/{id}", self.delete)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"

    async def _who(self, request):
        await asyncio.sleep(self.delay)
        if self.broken:
            raise web.HTTPInternalServerError(text="broken")
        body = await request.read()
        assert body[:4] == b"RIFF" and body[8:12] == b"WAVE"
        return body[44:45]

    async def info(self, _):
        return web.json_response({"speakers": [{"id": k, "samples": n} for k, n in self.samples.items()]})

    async def identify(self, request):
        self.asked += 1
        who = await self._who(request)
        if who == SHORT:
            return web.json_response({"speaker": None, "speaker_reason": "too short", "speech_seconds": 0.4})
        best = {JOHN: "john", LIKE_JOHN: "john", STEPH: "steph", GUEST: "steph"}[who]
        scores = {"john": 0.1, "steph": 0.1, best: 0.8 if who in (JOHN, STEPH) else 0.3}
        known = who in (JOHN, STEPH)
        return web.json_response({"speaker": best if known else None, "speaker_score": scores[best], "speaker_scores": scores,
                                  "speaker_reason": "match" if known else "below threshold", "speech_seconds": 2.0})

    async def put(self, request):
        self.samples.setdefault(request.match_info["id"], 0)
        return web.json_response({})

    async def add(self, request):
        pid, who = request.match_info["id"], await self._who(request)
        reason = "too short" if who == SHORT else "sounds different" if who == GUEST else None
        if reason is None:
            self.samples[pid] += 1
        return web.json_response({"added": reason is None, "reason": reason, "samples": self.samples[pid], "speech_seconds": 2.0})

    async def delete(self, request):
        self.samples.pop(request.match_info["id"], None)
        return web.json_response({"deleted": request.match_info["id"]})


class Cloud(stt.SpeechToTextEntity):
    """Stands in for Home Assistant Cloud: returns `words` once it has heard everything."""

    _attr_name, _attr_unique_id = "Cloud", "cloud"
    supported_languages = ["en-US"]
    supported_formats, supported_codecs = [stt.AudioFormats.WAV], [stt.AudioCodecs.PCM]
    supported_bit_rates = [stt.AudioBitRates.BITRATE_16]
    supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
    supported_channels = [stt.AudioChannels.CHANNEL_MONO]
    words, early = "", False

    async def async_process_audio_stream(self, metadata, stream):
        self.heard = b""
        async for chunk in stream:
            self.heard += chunk
            if self.early and len(self.heard) > 16000:
                break  # finds the end of speech itself
        if isinstance(self.words, Exception):
            raise self.words
        return stt.SpeechResult(self.words, stt.SpeechResultState.SUCCESS)


class Claude(conversation.ConversationEntity):
    """Stands in for the LLM agent: remembers what it was told, answers through the chat log."""

    _attr_name, _attr_unique_id = "Claude", "claude"
    supported_languages = "*"
    _attr_supports_streaming = True

    def __init__(self):
        self.told, self.reply = [], None

    async def _async_handle_message(self, user_input, chat_log):
        self.told.append((user_input.text, user_input.extra_system_prompt))
        self.history = [(c.role, c.content) for c in chat_log.content if c.role != "system"]
        self.tools = [t.tool_name for c in chat_log.content if c.role == "assistant" for t in c.tool_calls or []]
        if isinstance(self.reply, Exception):
            raise self.reply
        reply = self.reply or f"answer to {user_input.text}"
        chat_log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=self.entity_id, content=reply))
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(reply)
        return conversation.ConversationResult(response=response, conversation_id=chat_log.conversation_id)


class Entry:
    def __init__(self):
        self.unload, self.data = [], {"type": "master_config"}

    def async_on_unload(self, func):
        self.unload.append(func)


async def make_house(tmp_path, app_url):
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    hass.set_state(CoreState.running)
    hass.config.skip_pip = True
    hass.config.components |= {"ffmpeg", "http"}  # what text-to-speech and the web pages would need
    hass.http = types.SimpleNamespace(register_view=lambda *_: None, async_register_static_paths=None)
    conf = voice.DEFAULT_CONFIG.replace("http://e3156172-penny-voice-id:10351", app_url)
    path = tmp_path / voice.CONFIG_FILE
    path.parent.mkdir(parents=True)
    path.write_text(conf.replace("stt.home_assistant_link", "stt.cloud").replace("conversation.claude_conversation", "conversation.claude"))
    for part in ("homeassistant", "conversation", "stt", "assist_pipeline"):
        assert await async_setup_component(hass, part, {}), part
    hass.entry = Entry()
    web_client = aiohttp.ClientSession()  # Home Assistant's shared one needs its network set up
    voice.async_get_clientsession = lambda _hass: web_client
    hass.web_client = web_client
    house = types.SimpleNamespace(hass=hass, cloud=Cloud(), claude=Claude(), cid=None)
    add = lambda part, items: hass.data[part].async_add_entities(items)  # noqa: E731
    await add("stt", [house.cloud])
    await add("conversation", [house.claude])
    await penny_stt.async_setup_entry(hass, hass.entry, lambda e: hass.async_create_task(add("stt", e)))
    await penny_conversation.async_setup_entry(hass, hass.entry, lambda e: hass.async_create_task(add("conversation", e)))
    await voice.async_setup(hass, hass.entry)
    conversation_log.async_setup(hass, hass.entry)
    answers.async_setup(hass, hass.entry)
    await hass.async_block_till_done()
    house.voice = hass.data[voice.DATA]

    async def say(words, who=JOHN, new=True, audio=None):
        """One spoken request through the real pipeline; returns (what Penny said, keeps listening, words shown)."""
        from homeassistant.components import assist_pipeline as ap
        from homeassistant.components.assist_pipeline.pipeline import KEY_ASSIST_PIPELINE
        from homeassistant.helpers import chat_session

        house.cloud.words = words
        pcm = audio if audio is not None else who + bytes(64000 - 1)
        events = []

        async def stream():
            for i in range(0, len(pcm), 640):
                yield pcm[i:i + 640]

        store = hass.data[KEY_ASSIST_PIPELINE].pipeline_store
        pipe = next((p for p in store.async_items() if p.name == "Penny"), None) or await store.async_create_item(dict(
            name="Penny", language="en", conversation_engine="conversation.penny", conversation_language="en",
            stt_engine="stt.penny", stt_language="en-US", tts_engine=None, tts_language=None, tts_voice=None,
            wake_word_entity=None, wake_word_id=None, prefer_local_intents=True))
        with chat_session.async_get_chat_session(hass, None if new else house.cid, context=Context()) as session:
            house.cid = session.conversation_id
        await ap.async_pipeline_from_audio_stream(
            hass, context=Context(), event_callback=events.append,
            stt_metadata=stt.SpeechMetadata(language="en-US", format=stt.AudioFormats.WAV, codec=stt.AudioCodecs.PCM,
                                            bit_rate=stt.AudioBitRates.BITRATE_16, sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
                                            channel=stt.AudioChannels.CHANNEL_MONO),
            stt_stream=stream(), pipeline_id=pipe.id, conversation_id=house.cid, device_id=None,
            start_stage=ap.PipelineStage.STT, end_stage=ap.PipelineStage.INTENT,
            audio_settings=ap.AudioSettings(is_vad_enabled=False))
        house.events = {e.type: e.data for e in events}
        if ap.PipelineEventType.ERROR in house.events:
            return ("ERROR " + house.events[ap.PipelineEventType.ERROR]["code"], False, None)
        out = house.events[ap.PipelineEventType.INTENT_END]["intent_output"]
        return (out["response"]["speech"].get("plain", {}).get("speech"), out["continue_conversation"],
                house.events[ap.PipelineEventType.STT_END]["stt_output"]["text"])

    async def typed(words):
        r = await conversation.async_converse(hass, words, None, Context(), agent_id="conversation.penny")
        return r.response.speech["plain"]["speech"]

    # Home Assistant handles every request in a task of its own
    house.say = lambda *a, **kw: asyncio.create_task(say(*a, **kw))
    house.typed = lambda words: asyncio.create_task(typed(words))
    return house


async def close_house(house):
    for func in house.hass.entry.unload:
        func()
    await house.hass.web_client.close()
    await house.hass.async_stop(force=True)


@pytest.fixture
async def app():
    app = FakeApp()
    await app.start()
    yield app
    await app.runner.cleanup()


@pytest.fixture
async def house(tmp_path, app):
    house = await make_house(tmp_path, app.url)
    yield house
    await close_house(house)


def sensor(house):
    return house.hass.states.get(voice.SENSOR)


async def test_claude_is_told_who_is_speaking(house):
    assert (await house.say("what is on my list", JOHN))[0] == "answer to what is on my list"
    text, told = house.claude.told[-1]
    assert text == "what is on my list" and "is John, recognized" in told and "John's Tasks" in told and "Steph" not in told
    assert sensor(house).state == "John" and sensor(house).attributes["tasks"] == "todo.john_tasks"
    await house.say("what is on my list", STEPH)
    assert "is Steph, recognized" in house.claude.told[-1][1] and "John" not in house.claude.told[-1][1]
    await house.say("what is on my list", GUEST)
    assert "was not recognized" in house.claude.told[-1][1] and "Steph" not in house.claude.told[-1][1]
    assert sensor(house).state == "unknown" and sensor(house).attributes["tasks"] is None


async def test_the_real_speech_service_gets_the_same_audio(house):
    await house.say("hello there penny")
    assert house.cloud.heard == JOHN + bytes(63999)


async def test_short_replies_keep_the_speaker_within_a_conversation(house):
    await house.say("what should we cook", JOHN)
    await house.say("yes", SHORT, new=False)
    assert "is John" in house.claude.told[-1][1]
    await house.say("and for the weekend", LIKE_JOHN, new=False)
    assert "is John" in house.claude.told[-1][1]
    await house.say("what about my calendar then", GUEST, new=False)  # closest to Steph: not John any more
    assert "was not recognized" in house.claude.told[-1][1]
    await house.say("yes", SHORT)  # a new conversation starts from nothing
    assert "was not recognized" in house.claude.told[-1][1]


@pytest.mark.parametrize("trouble", ["broken", "slow", "gone"])
async def test_requests_work_without_the_app(house, app, monkeypatch, trouble, caplog):
    monkeypatch.setattr(voice, "ANSWER_WAIT", 0.2)
    app.broken, app.delay = trouble == "broken", 1 if trouble == "slow" else 0
    if trouble == "gone":
        house.voice.app = "http://127.0.0.1:1"
    assert await house.say("what is on my list") == ("answer to what is on my list", False, "what is on my list")
    assert house.claude.told[-1][1] == f"{penny_conversation.TALK}\n{SILENCE.PROMPT}" and sensor(house).state == "unknown"
    assert "no answer from the app" in caplog.text
    assert (await house.say("learn my voice, I'm John"))[0].startswith("Okay John" if trouble != "gone" else "Sorry, my voice")


async def test_speech_service_that_stops_listening_early(house):
    house.cloud.early = True
    await house.say("what is on my list", STEPH)
    assert "is Steph" in house.claude.told[-1][1]


async def test_speech_errors_come_through(house):
    assert (await house.say(""))[0] == "ERROR stt-no-text-recognized"
    assert (await house.say(ValueError("cloud is down")))[0] == "ERROR stt-stream-failed"
    house.voice.stt_entity = "stt.missing"
    assert (await house.say("hello"))[0].startswith("ERROR stt")


async def test_typed_requests_are_passed_on_as_they_are(house):
    await house.say("hello penny how are you", JOHN)
    assert await house.typed("what is on my list") == "answer to what is on my list"
    assert house.claude.told[-1] == ("what is on my list", penny_conversation.TALK)
    assert "at the wall" in await house.typed("learn my voice")


async def test_learning_a_voice(house, app):
    n = len(house.claude.told)
    said, more, _ = await house.say("learn my voice")
    assert said == "Whose voice is this, John or Steph?" and more
    said, more, _ = await house.say("umm", new=False)
    assert said.startswith("Sorry, whose voice") and more
    said, more, _ = await house.say("I'm Stephanie", new=False)
    assert voice.SENTENCES[0] in said and more
    # a command said now is a sample, not a command
    said, more, shown = await house.say("turn off all the lights", STEPH, new=False)
    assert said == f"Got it, 1 of 10. Now say: {voice.SENTENCES[1]}." and more and shown == voice.SAMPLE_TEXT
    said, more, _ = await house.say("the kettle", SHORT, new=False)
    assert "didn't hear enough" in said and voice.SENTENCES[1] in said and more
    for i in range(2, 10):
        said, more, _ = await house.say("words", STEPH, new=False)
        assert said.startswith(f"Got it, {i} of 10") and more
    said, more, _ = await house.say("words", GUEST, new=False)
    assert "didn't sound like Steph" in said and more
    assert await house.say("words", STEPH, new=False) == ("All done. I know your voice now, Steph.", False, voice.SAMPLE_TEXT)
    assert app.samples == {"steph": 10} and len(house.claude.told) == n  # Claude saw none of it
    said, more, _ = await house.say("learn Steph's voice", GUEST)
    assert said.startswith("I already know Steph's voice") and not more
    assert (await house.say("what is next", STEPH))[0] == "answer to what is next"


@pytest.mark.parametrize(("reply", "listens"), [
    ("Which day should I put the eyebrow wax on? I'll use tomorrow, Wednesday, unless you tell me otherwise.", True),
    ("Sure, what's the event, and when is it? Let me know the date and which calendar.", True),
    ("Which day?", True),
    ("Eyebrow wax is on the family calendar tomorrow at 1.", False),
    ('Added "Dinner at Mom\'s?" to Friday.', False),
])
async def test_penny_keeps_listening_after_any_question(house, reply, listens):
    house.claude.reply = reply
    assert (await house.say("eyebrow wax at one", STEPH))[:2] == (reply, listens)
    assert "Nothing happens after you finish a reply" in house.claude.told[-1][1]


async def test_claude_does_not_doubt_a_voice_lesson(house, app):
    await house.say("learn my voice", STEPH)
    await house.say("Steph", STEPH, new=False)
    for _ in range(voice.SAMPLES):
        said = (await house.say("whatever", STEPH, new=False))[0]
    assert said == "All done. I know your voice now, Steph."
    await house.say("what is on tomorrow", STEPH, new=False)
    told = house.claude.told[-1][1]
    assert said in told and "never correct" in told and "Got it, 9" not in told and voice.SAMPLE_TEXT not in told
    assert house.claude.history == [("user", "what is on tomorrow")]
    # The next request still knows, and Claude's own answers stay in its history.
    await house.say("and the day after", STEPH, new=False)
    assert said in house.claude.told[-1][1]
    assert house.claude.history == [("user", "what is on tomorrow"), ("assistant", "answer to what is on tomorrow"), ("user", "and the day after")]
    # A new conversation starts clean.
    await house.say("hello there", STEPH)
    assert "House:" not in (house.claude.told[-1][1] or "")


async def test_claude_does_not_doubt_quick_commands(house):
    from homeassistant.components.conversation import get_agent_manager

    async def added(user_input, result):
        return "Added milk to the shopping list."

    unregister = get_agent_manager(house.hass).register_trigger(["add milk please"], added)
    await house.say("what is for dinner", JOHN)
    assert (await house.say("add milk please", JOHN, new=False))[0] == "Added milk to the shopping list."
    await house.say("and what is for lunch", JOHN, new=False)
    unregister()
    told = house.claude.told[-1][1]
    assert 'Asked: "add milk please" House: "Added milk to the shopping list."' in told
    assert house.claude.history == [("user", "what is for dinner"), ("assistant", "answer to what is for dinner"), ("user", "and what is for lunch")]
    assert house.claude.tools == []


async def test_stopping_and_resuming(house, app):
    await house.say("learn my voice this is John")
    await house.say("words", JOHN, new=False)
    assert (await house.say("never mind", SHORT))[0] == "Okay, I'll stop there. I have 1 of 10 sentences for John."
    assert (await house.say("what time is dinner"))[0] == "answer to what time is dinner"
    said, more, _ = await house.say("Learn John's voice.")
    assert "9 sentences" in said and voice.SENTENCES[1] in said and more
    house.voice.learning.until = 0  # walked away
    assert (await house.say("what time is dinner"))[0] == "answer to what time is dinner"
    await house.say("learn my voice i'm john")
    for _ in range(2):
        assert (await house.say("words", SHORT, new=False))[1]
    assert not (await house.say("words", SHORT, new=False))[1] and house.voice.learning is None


@pytest.mark.parametrize("words", ["record a voice memo", "can you remember the voice actor", "remember my birthday", "remember her voice lesson"])
async def test_other_requests_are_not_mistaken_for_learning(house, words):
    assert (await house.say(words))[0] == f"answer to {words}"


def spoken(seconds=0.8, level=3000, pause=0.8):
    """A quiet room with something said in it."""
    rng = np.random.default_rng(1)
    parts = [rng.normal(0, 30, int(16000 * 0.6)), rng.normal(0, level, int(16000 * seconds)), rng.normal(0, 30, int(16000 * pause))]
    return np.concatenate(parts).clip(-32768, 32767).astype("<i2").tobytes()


async def service(house, **data):
    return await house.hass.services.async_call("view_assist", "penny_voice", data, blocking=True, return_response=True)


async def test_practicing_the_wake_word(house, tmp_path):
    say, on, _ = await house.say("practice your name", JOHN)
    assert say.startswith("Okay John") and "normal voice" in say and on
    folder = tmp_path / voice.wake_samples.FOLDER
    # not understood at all is fine: those are the ones worth having
    for n, words in enumerate(["Hey Penny.", "", "A penny"] + ["Hey Penny."] * 16, 1):
        say, on, shown = await house.say(words, audio=spoken(), new=False)
        assert on and shown == voice.SAMPLE_TEXT, (n, say)
        assert len(list(folder.glob("john_*.wav"))) == n
    assert "Last one" in say
    say, on, _ = await house.say("Hey Penny.", audio=spoken(), new=False)
    assert "all 20" in say and not on and house.claude.told == []
    await house.say("what is on my list", JOHN)
    assert house.claude.told[-1][0] == "what is on my list"
    items = (await service(house, action="wake_samples"))["samples"]
    assert len(items) == 20 and {i["style"] for i in items} >= {"fast", "room"} and 0.7 < items[0]["seconds"] < 0.95
    wav = base64.b64decode((await service(house, action="wake_samples", name=items[0]["name"]))["wav"])
    assert wav[:4] == b"RIFF" and wav[44:] == spoken()
    assert "error" in await service(house, action="wake_samples", name="../../secrets.yaml")
    assert (await service(house, action="wake_delete", name=items[0]["name"]))["deleted"] == 1
    assert (await service(house, action="wake_delete", person="john"))["deleted"] == 19


async def test_practice_misses_stopping_and_strangers(house, tmp_path):
    say, on, _ = await house.say("learn how I say your name", GUEST)
    assert "Who is this" in say and on
    say, on, _ = await house.say("it's Steph", new=False)
    assert say.startswith("Okay Steph") and on
    say, on, _ = await house.say("", audio=spoken(0), new=False)
    assert "I missed that" in say and on
    say, on, _ = await house.say("so what are we going to have for dinner", audio=spoken(2.2), new=False)
    assert "two words" in say and on
    await house.say("Hey Penny", audio=spoken(), new=False)
    assert await house.say("never mind", audio=spoken(), new=False) == ("Okay, I'll stop there. I kept 1.", False, voice.SAMPLE_TEXT)
    assert "at the wall" in await house.typed("practice your name")


@pytest.mark.parametrize("words", [
    "practice your name", "learn my hey penny", "train your wake word", "practise hey Penny", "work on hearing me",
    "learn how I say your name", "learn to hear me"])
def test_ways_to_ask_for_practice(words):
    assert voice.wake_samples.PRACTICE.search(words)


@pytest.mark.parametrize("words", ["what is your name", "add practice piano to my list", "when is the train", "learn my voice",
                                   "teach me a joke", "add soccer practice to the calendar", "can you hear me"])
def test_not_asking_for_practice(words):
    assert not voice.wake_samples.PRACTICE.search(words)


async def test_status_and_forget(house, app):
    app.samples["john"] = 10
    await house.say("a secret question", JOHN)
    ask = lambda **d: house.hass.services.async_call("view_assist", "penny_voice", d, blocking=True, return_response=True)  # noqa: E731
    status = await ask(action="status")
    assert status["app"]["speakers"] == [{"id": "john", "samples": 10}]
    assert status["recent"][-1]["person"] == "john" and "secret" not in json.dumps(status)
    assert await ask(action="forget", person="john") == {"deleted": "john"} and app.samples == {}
    with pytest.raises(Exception, match="person"):
        await ask(action="forget", person="nobody")


async def test_sensor_forgets(house, monkeypatch):
    monkeypatch.setattr(voice, "SENSOR_SECONDS", 1)
    await house.say("hello there penny", JOHN)
    assert sensor(house).state == "John"
    await asyncio.sleep(1.5)
    assert sensor(house).state == "unknown"


async def test_log_has_every_question_and_who_asked(house, tmp_path):
    await house.say("first question here", JOHN)
    await house.say("second question here", GUEST, new=False)
    await house.typed("typed question")
    await house.hass.async_block_till_done()
    for _ in range(40):  # the log is written in the background
        rows = conversation_log._read(tmp_path / "penny" / "conversations", 2)
        if sum(r["role"] == "user" for r in rows) == 3:
            break
        await asyncio.sleep(0.05)
    asked = [(r["text"], r.get("speaker")) for r in rows if r["role"] == "user"]
    assert asked == [("first question here", "john"), ("second question here", "unknown"), ("typed question", None)]
    turns = conversation_log.summarize(rows)["conversations"][0]["turns"]
    assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant"] and turns[0]["speaker"] == "john"


async def test_notes_of_background_work_are_not_shown_as_answers(house, monkeypatch):
    from homeassistant.helpers import chat_session

    shown = []
    house.hass.bus.async_listen("penny_answer", callback(lambda e: shown.append(e.data["answer"])))
    monkeypatch.setattr(answers, "_satellites", lambda _hass: ["assist_satellite.wall"])
    house.hass.states.async_set("assist_satellite.wall", "responding")
    for agent, text in (("ai_task.penny_research", '{"title": "Curry"}'), ("conversation.claude", "Curry it is.")):
        with (chat_session.async_get_chat_session(house.hass, None, context=Context()) as session,
              conversation.async_get_chat_log(house.hass, session) as log):
            log.async_add_user_content(conversation.UserContent("x"))
            log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=agent, content=text))
    await house.hass.async_block_till_done()
    assert shown == ["Curry it is."]


async def test_an_error_is_not_read_out(house):
    from homeassistant.exceptions import HomeAssistantError

    house.claude.reply = HomeAssistantError("Error code: 400 - {'type': 'error', 'error': {}}")
    said, listens, _ = await house.say("Make a sticky note.")
    assert said == penny_conversation.SORRY and not listens


SILENCE = sys.modules["pv.penny.silence"]
SELFTEST = sys.modules["pv.penny.selftest"]


async def test_talk_that_is_not_for_her_gets_no_answer(house, monkeypatch):
    shown = []
    house.hass.bus.async_listen("penny_answer", callback(lambda e: shown.append(e.data["answer"])))
    monkeypatch.setattr(answers, "_satellites", lambda _hass: ["assist_satellite.wall"])
    house.hass.states.async_set("assist_satellite.wall", "processing")
    for reply in ("(silence)", " (Silence). ", "(silence) Was that a question?"):
        house.claude.reply = reply
        assert (await house.say("Right. Yeah."))[:2] == ("", False)
    assert SILENCE.TOKEN in house.claude.told[-1][1]
    for reply in ("Silence is golden.", "The silence setting is off."):
        house.claude.reply = reply
        assert (await house.say("Play some silence."))[0] == reply
    await house.hass.async_block_till_done()
    assert shown == ["Silence is golden.", "The silence setting is off."]


async def test_typed_requests_are_never_ignored(house):
    house.claude.reply = "Yes?"
    await house.typed("Right. Yeah.")
    assert SILENCE.TOKEN not in (house.claude.told[-1][1] or "")


async def test_selftest_runs_the_real_pipeline(house, tmp_path):
    await house.say("hello")  # makes the pipeline
    hass = house.hass
    log = tmp_path / "penny" / "conversations"
    await asyncio.sleep(0.5)  # the log is written in the background
    lines = sum(len(f.read_text().splitlines()) for f in log.glob("*.jsonl"))
    (tmp_path / "view_assist" / "penny_tests.yaml").write_text("""
marker: zebra
cases:
  - {name: fine, say: "good question", says: "answer to good", listens: false}
  - {name: wrong, say: "bad question", says: "nothing like it", max: 5}
  - {name: two turns, turns: [{say: "one", says: one}, {say: "two", says: two}]}
  - {name: unknown phrase, say: "xyzzy", match: HassTurnOn}
""")
    test = SELFTEST.SelfTest(hass)
    started = await test.handle(types.SimpleNamespace(data={"action": "run", "group": "all"}))
    assert started == {"started": True, "cases": 4}
    await test.task
    state = hass.states.get(SELFTEST.SENSOR)
    assert state.state == "failed" and state.attributes["done"] == 4
    assert [f["name"] for f in state.attributes["failed"]] == ["wrong", "unknown phrase"]
    assert house.claude.history[0] == ("user", "one")  # the same conversation
    await asyncio.sleep(0.5)
    after = [x for f in log.glob("*.jsonl") for x in f.read_text().splitlines()]
    assert len(after) == lines, after  # not in the log


def test_selftest_judges_answers():
    good = {"answer": "It's 40 degrees.", "local": True, "listens": False, "card": True, "tools": [], "seconds": 0.1}
    judge = SELFTEST.problems
    assert judge({"fast": True, "says": ["degrees"], "card": True, "max": 1}, good) == []
    assert judge({"fast": True}, {**good, "local": False}) == ["went to Claude"]
    assert judge({"silent": True}, good) == ["should have stayed silent"]
    assert judge({}, {**good, "answer": ""}) == ["said nothing"]
    assert judge({"silent": True}, {**good, "answer": ""}) == []
    assert judge({}, {**good, "tools": ["intent__schedule_command"]}) == ["used schedule_command"]
    assert judge({"match": "HassTurnOn", "targets": "light.a"}, {"intent": "HassTurnOn", "targets": ["light.b"]})
    assert judge({"says": "x"}, {"error": "boom"}) == ["error: boom"]
    assert judge({}, {**good, "answer": "word " * 66}) == ["66 words, more than 65"]
    assert judge({}, {**good, "answer": "See https://a.b"}) and judge({}, {**good, "answer": "**Done**"})
    assert judge({}, {**good, "answer": "Milk - two bottles, 5 * 3"}) == []


def test_selftest_refuses_a_typo_in_the_cases(tmp_path):
    (tmp_path / "t.yaml").write_text("cases: [{name: a, say: b, sais: c}]")
    with pytest.raises(ValueError, match="sais"):
        SELFTEST.load(tmp_path / "t.yaml")


def test_recordings_stay_out_of_the_backed_up_config_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(voice.wake_samples, "SHARE", tmp_path / "share")
    assert voice.wake_samples.folder(tmp_path) == tmp_path / voice.wake_samples.FOLDER
    (tmp_path / "share").mkdir()
    assert voice.wake_samples.folder(tmp_path) == tmp_path / "share" / "penny_wake"


def test_an_empty_list_of_failures_is_no_tool_error():
    def flags(result):
        rows = [
            {"ts": "2026-12-31T09:00:00-05:00", "conversation_id": "c", "role": "user", "text": "Hallway to 70"},
            {"ts": "2026-12-31T09:00:01-05:00", "conversation_id": "c", "role": "tool_result", "tool_name": "x", "result": result},
            {"ts": "2026-12-31T09:00:02-05:00", "conversation_id": "c", "role": "assistant", "text": "Done."},
        ]
        return conversation_log.summarize(rows)["conversations"][0]["flags"]

    assert "tool_error" not in flags('{"response_type": "action_done", "data": {"success": [{"name": "Hallway"}], "failed": []}}')
    assert "tool_error" in flags('{"data": {"success": [], "failed": [{"name": "Hallway"}]}}')
    assert "tool_error" in flags('{"error": "No such list"}')
