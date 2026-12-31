"""Penny: who is speaking?

The Penny Voice ID app (jgrana/penny-kiosk, `penny_voice_id`) compares the audio of a request with the
voices it knows. This module is Home Assistant's side of it:

- `stt.penny` (../stt.py) passes the audio to Home Assistant Cloud exactly as before and a copy to the app.
- `conversation.penny` (../conversation.py) passes the request to Claude with one extra line: who said it.
- `sensor.penny_speaker` holds the name for half a minute, for the voice automations that answer without Claude
  (attributes: person, tasks, calendar, score, reason). It is "unknown" the rest of the time.
- "Hey Penny, learn my voice" records ten sentences, one after the other. While that runs, what is said is
  only a sample: it is never carried out as a command.
- "Hey Penny, practice your name" records the wake word twenty times, for training it (wake_samples.py).
- Service `view_assist.penny_voice` (returns a response), for John, not for Claude:
    action: status     -> the app, the voices it knows, the last requests (names and scores, no words)
    action: calibrate  -> how well the voices can be told apart
    action: forget     -> person: delete that voice
    action: wake_samples -> the recordings of "Hey Penny"; with name: that one (base64 WAV)
    action: wake_delete  -> name or person: delete recordings of "Hey Penny"

If the app is missing, slow or broken, requests work as they did without it. This is a convenience, not a
lock: a recording can fool it, so nothing may be unlocked or approved because of who seems to be speaking.

People are listed in /config/view_assist/penny_voice.yaml (created on first start).
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import wave
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
import voluptuous as vol
import yaml

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from . import wake_samples

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_voice"
SENSOR = "sensor.penny_speaker"
DATA = f"{DOMAIN}_penny_voice"
CONFIG_FILE = "view_assist/penny_voice.yaml"

RATE, WIDTH = 16000, 2
MAX_SECONDS = 20  # of audio kept (in memory only) to recognize a voice
ANSWER_WAIT = 2.0  # longest wait for the app once the words are known; after a quiet hour it needs more than one second
CALL_TIMEOUT = 5
SENSOR_SECONDS = 30
REMEMBER_SECONDS = 180  # a short "yes" in the same conversation is still the same person

SAMPLES = 10
LEARN_SECONDS = 90  # without a new sentence, recording ends
MAX_MISSES = 3
MAX_PRACTICE_MISSES = 6  # a room with other people in it makes for more of them
SAMPLE_TEXT = "Voice sample"  # stands in for the words of a sample, so no automation can act on them

DEFAULT_CONFIG = """\
# Penny: whose voices to tell apart (penny-view-assist penny/voice.py).
# Say "Hey Penny, learn my voice" at the wall to record someone listed here.
# After editing, reload View Assist (Settings > Devices & services) or restart.
app: http://e3156172-penny-voice-id:10351
speech_to_text: stt.home_assistant_link     # turns speech into words
agent: conversation.claude_conversation     # answers
people:
  - id: john
    name: John
    heard_as: [john, jon, jonathan]
    tasks: todo.john_tasks
    calendar: calendar.jonathan_grana_personal
    about: "John's own to-do list is \\"John's Tasks\\" and John's own calendar is \\"Jonathan Grana Personal\\"."
  - id: steph
    name: Steph
    heard_as: [steph, stephanie, stef, steff, steffi, stephie]
    tasks: todo.steph_tasks
    about: "Steph's own to-do list is \\"Steph's Tasks\\"."
"""

# Read aloud one at a time. Long enough to learn from, with varied sounds.
SENTENCES = (
    "The kettle is on and the soup smells good tonight",
    "We walked along the river until it started to rain",
    "My favorite chair is the blue one by the big window",
    "There were seven yellow taxis waiting on the corner",
    "Daisy chased a squirrel around the oak tree twice",
    "I think we should paint the bookshelf green this spring",
    "The train was late, so I read half of my book",
    "Fresh bread and butter is all I need for breakfast",
    "Those old photographs were hiding under the staircase",
    "It gets dark early now, but I like the quiet",
)

LEARN = re.compile(r"\b(?P<verb>learn|remember)\s+(?P<who>my|\w+?)(?:'s|’s|s)?\s+voice\b", re.I)
CANCEL = re.compile(r"^\W*(?:stop|cancel|never ?mind|quit|enough|that'?s enough|forget it)\b", re.I)


@dataclass
class Person:
    id: str
    name: str
    heard_as: tuple[str, ...]
    about: str = ""
    tasks: str | None = None
    calendar: str | None = None


@dataclass
class VoiceRun:
    """What is known about the voice of the request being handled."""

    available: bool = False  # the app answered
    person: Person | None = None
    best: str | None = None  # closest voice, also when it was not close enough
    score: float | None = None
    reason: str = ""
    seconds: float = 0.0
    sample: dict[str, Any] | None = None  # set while recording a voice: what became of this sentence


# Set by stt.penny and read by conversation.penny: Home Assistant runs both steps of a voice request in one
# task. Typed requests never go through stt.penny, so they see None.
CURRENT: ContextVar[VoiceRun | None] = ContextVar("penny_voice_run", default=None)


@dataclass
class Learning:
    """Recording one person's voice."""

    person: Person | None  # None: still asking whose voice it is
    samples: int = 0
    misses: int = 0
    until: float = field(default_factory=lambda: time.monotonic() + LEARN_SECONDS)
    wake: bool = False  # recording "Hey Penny", not a voice


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    people = [
        Person(
            id=str(p["id"]),
            name=str(p.get("name") or p["id"]),
            heard_as=tuple(str(h).lower() for h in (p.get("heard_as") or [p["id"]])),
            about=str(p.get("about") or ""),
            tasks=p.get("tasks"),
            calendar=p.get("calendar"),
        )
        for p in data.get("people") or []
        if p.get("id")
    ]
    return {
        "app": str(data.get("app") or "").rstrip("/"),
        "speech_to_text": data.get("speech_to_text") or "stt.home_assistant_link",
        "agent": data.get("agent") or "conversation.claude_conversation",
        "people": people,
    }


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(WIDTH)
        wav.setframerate(RATE)
        wav.writeframes(pcm[: len(pcm) - len(pcm) % WIDTH])
    return out.getvalue()


class PennyVoice:
    """The people, the app and the recording session."""

    def __init__(self, hass: HomeAssistant, conf: dict[str, Any]) -> None:
        self.hass = hass
        self.app: str = conf["app"]
        self.stt_entity: str = conf["speech_to_text"]
        self.agent: str = conf["agent"]
        self.people: list[Person] = conf["people"]
        self.learning: Learning | None = None
        self.recent: deque[dict[str, Any]] = deque(maxlen=20)
        self._last_speaker: dict[str, tuple[Person, float]] = {}
        self._unset_sensor: Any = None

    # --- the app ---

    async def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        session = async_get_clientsession(self.hass)
        async with session.request(
            method, f"{self.app}/api/{path}", timeout=aiohttp.ClientTimeout(total=CALL_TIMEOUT), **kwargs
        ) as resp:
            if resp.status >= 400:
                raise aiohttp.ClientError(f"HTTP {resp.status}: {(await resp.text())[:200]}")
            return await resp.json()

    def person(self, person_id: str | None) -> Person | None:
        return next((p for p in self.people if p.id == person_id), None)

    def person_heard(self, text: str) -> Person | None:
        """The one person named in a sentence; None if nobody or several are."""
        words = set(re.findall(r"[a-z]+", re.sub(r"['’]s\b", "", text.lower())))
        found = [p for p in self.people if words & set(p.heard_as)]
        return found[0] if len(found) == 1 else None

    # --- one spoken request ---

    def listen(self) -> Listener:
        return Listener(self)

    async def _identify(self, pcm: bytes) -> VoiceRun:
        data = await self._call("POST", "identify", data=_wav(pcm))
        scores = data.get("speaker_scores") or {}
        return VoiceRun(
            available=True,
            person=self.person(data.get("speaker")),
            best=max(scores, key=scores.get) if scores else None,
            score=data.get("speaker_score"),
            reason=str(data.get("speaker_reason") or ""),
            seconds=float(data.get("speech_seconds") or 0),
        )

    def active_learning(self) -> Learning | None:
        if self.learning and time.monotonic() > self.learning.until:
            self.learning = None
        return self.learning

    async def _sample(self, learning: Learning, pcm: bytes) -> VoiceRun:
        person = learning.person
        assert person is not None
        try:
            await self._call("PUT", f"speakers/{person.id}", json={"name": person.name})
            outcome = await self._call("POST", f"speakers/{person.id}/samples", data=_wav(pcm))
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Penny voice: the sample was not saved: %s", err)
            return VoiceRun(sample={"added": False, "reason": "app"})
        return VoiceRun(available=True, person=person, sample=outcome, seconds=outcome.get("speech_seconds", 0))

    @property
    def wake_folder(self) -> Path:
        return wake_samples.folder(Path(self.hass.config.config_dir))

    async def _wake_sample(self, learning: Learning, pcm: bytes, text: str) -> VoiceRun:
        """One "Hey Penny". It is kept even when the words weren't understood: those are the useful ones."""
        person = learning.person
        assert person is not None
        heard = wake_samples.listen(pcm, text)
        outcome: dict[str, Any] = {"added": False, "reason": heard.reason, "wake": True, "level": heard.level, "noise": heard.noise}
        if heard.ok:
            style = wake_samples.STYLES[min(learning.samples, len(wake_samples.STYLES) - 1)][0]
            stamp = dt_util.utcnow().strftime("%Y%m%dT%H%M%S%f")[:-3]
            try:
                await self.hass.async_add_executor_job(wake_samples.save, self.wake_folder, person.id, stamp, style, pcm)
                outcome["added"] = True
            except OSError as err:
                _LOGGER.warning("Penny voice: the recording was not saved: %s", err)
                outcome["reason"] = "app"
        return VoiceRun(available=True, person=person, sample=outcome, seconds=heard.seconds)

    @callback
    def note(self, run: VoiceRun) -> None:
        """Publish who spoke, for automations and for `status`."""
        now = dt_util.now().isoformat(timespec="seconds")
        self.recent.append({
            "at": now,
            "person": run.person.id if run.person else None,
            "closest": run.best,
            "score": run.score,
            "reason": run.reason if run.available else "no answer from the app",
            "speech_seconds": run.seconds,
            "sample": run.sample,
        })
        p = run.person
        self._set_sensor(p.name if p else "unknown", {
            "person": p.id if p else None,
            "tasks": p.tasks if p else None,
            "calendar": p.calendar if p else None,
            "score": run.score,
            "reason": run.reason,
        })
        self._unset_sensor = async_call_later(self.hass, SENSOR_SECONDS, self._sensor_timeout)

    @callback
    def _sensor_timeout(self, _now: Any) -> None:
        self._unset_sensor = None
        self._set_sensor("unknown", {})

    @callback
    def _set_sensor(self, state: str, attributes: dict[str, Any]) -> None:
        if self._unset_sensor:
            self._unset_sensor()
            self._unset_sensor = None
        self.hass.states.async_set(
            SENSOR, state, {"friendly_name": "Penny: who is speaking", "icon": "mdi:account-voice", **attributes}
        )

    @callback
    def stop(self) -> None:
        self._set_sensor("unknown", {})

    # --- what Claude is told ---

    def line_for(self, run: VoiceRun, conversation_id: str | None) -> str | None:
        """The extra instruction for this request."""
        now = time.monotonic()
        self._last_speaker = {
            c: v for c, v in self._last_speaker.items() if now - v[1] < REMEMBER_SECONDS
        }
        person = run.person
        if not person and conversation_id and (last := self._last_speaker.get(conversation_id)):
            # Too short to tell, or most like the person who was just speaking: still them.
            if not run.available or run.reason == "too short" or run.best == last[0].id:
                person = last[0]
        if person:
            if conversation_id:
                self._last_speaker[conversation_id] = (person, now)
            return (
                f"The person speaking now is {person.name}, recognized by voice. "
                f"\"I\", \"me\" and \"my\" mean {person.name}. {person.about} "
                "Use this quietly; don't mention voice recognition unless asked who is speaking."
            ).replace("  ", " ")
        if not run.available:
            return None
        return (
            "The voice of the person speaking now was not recognized. Don't guess who it is: use the shared "
            "lists and calendar, and ask who it is only if the request can't be done without knowing."
        )

    # --- "learn my voice" ---

    async def learn_reply(self, text: str, run: VoiceRun | None) -> tuple[str, bool] | None:
        """(what Penny says, keep listening), or None if this request is not about learning a voice."""
        learning = self.active_learning()
        if learning is None:
            if wake_samples.PRACTICE.search(text) and not LEARN.search(text):
                return self._practice(text, run)
            match = LEARN.search(text)
            if not match or match.group("who").lower() in ("a", "the"):
                return None
            if run is None:
                return "I can only learn a voice by hearing it. Say that to me at the wall.", False
            if not self.people:
                return "I don't have anyone set up to learn yet.", False
            person = self.person_heard(text)
            if match.group("who").lower() != "my" and not person:
                if match.group("verb").lower() != "learn":
                    return None
                return f"I can only learn the voices of {self._names('and')}.", False
            if person:
                return await self._begin(person)
            self.learning = Learning(None)
            return f"Whose voice is this, {self._names('or')}?", True

        if learning.person is None:
            if CANCEL.match(text):
                self.learning = None
                return "Okay, never mind.", False
            if person := self.person_heard(text):
                return self._begin_practice(person) if learning.wake else await self._begin(person)
            return self._miss(learning, f"Sorry, whose voice is this, {self._names('or')}?")

        if run is None:
            return None  # a typed request while someone is recording at the wall
        outcome = run.sample
        name = learning.person.name
        if learning.wake:
            return self._practice_reply(learning, outcome)
        if outcome is None or outcome.get("reason") == "cancelled":
            self.learning = None
            return f"Okay, I'll stop there. I have {learning.samples} of {SAMPLES} sentences for {name}.", False
        if outcome.get("added"):
            learning.samples = int(outcome.get("samples") or learning.samples + 1)
            learning.misses = 0
            learning.until = time.monotonic() + LEARN_SECONDS
            if learning.samples >= SAMPLES:
                self.learning = None
                return f"All done. I know your voice now, {name}.", False
            return f"Got it, {learning.samples} of {SAMPLES}. Now say: {SENTENCES[learning.samples]}.", True
        say = f"Please say: {SENTENCES[min(learning.samples, SAMPLES - 1)]}."
        if outcome.get("reason") == "app":
            self.learning = None
            return "Sorry, I couldn't save that. My voice recognition isn't answering.", False
        if outcome.get("reason") == "sounds different":
            return self._miss(learning, f"That didn't sound like {name}. {say}")
        return self._miss(learning, f"I didn't hear enough. {say}")

    def _practice(self, text: str, run: VoiceRun | None) -> tuple[str, bool]:
        if run is None:
            return "I need to hear you for that. Ask me at the wall.", False
        if not self.people:
            return "I don't have anyone set up to learn from yet.", False
        if person := self.person_heard(text) or run.person:
            return self._begin_practice(person)
        self.learning = Learning(None, wake=True)
        return f"Happy to. Who is this, {self._names('or')}?", True

    def _begin_practice(self, person: Person) -> tuple[str, bool]:
        self.learning = Learning(person, wake=True)
        return (f"Okay {person.name}, this takes about two minutes. Each time I stop talking, say \"Hey Penny\". "
                f"First, {wake_samples.STYLES[0][1]}."), True

    def _practice_reply(self, learning: Learning, outcome: dict[str, Any] | None) -> tuple[str, bool]:
        assert learning.person is not None
        styles, name = wake_samples.STYLES, learning.person.name
        if outcome is None or outcome.get("reason") == "cancelled":
            self.learning = None
            return f"Okay, I'll stop there. I kept {learning.samples}.", False
        how = styles[min(learning.samples, len(styles) - 1)][1]
        if outcome.get("reason") == "app":
            self.learning = None
            return "Sorry, I couldn't save that.", False
        if not outcome.get("added"):
            missed = "I missed that"
            if outcome.get("reason") == "long":
                missed = "I heard more than that. Wait for the room to be quiet, then only the two words" if learning.misses else "Just the two words"
            return self._miss(learning, f"{missed}: {how}.", "practice your name")
        learning.samples += 1
        learning.misses = 0
        learning.until = time.monotonic() + LEARN_SECONDS
        if learning.samples >= len(styles):
            self.learning = None
            return f"That's all {len(styles)}. Thank you, {name}. I'll be better at hearing you after my next training.", False
        how = styles[learning.samples][1]
        count = f"{learning.samples} down. " if learning.samples in (5, 10, 15) else ""
        return f"{count}{how[0].upper()}{how[1:]}.", True

    def _miss(self, learning: Learning, say: str, again: str = "learn my voice") -> tuple[str, bool]:
        learning.misses += 1
        learning.until = time.monotonic() + LEARN_SECONDS
        if learning.misses >= (MAX_PRACTICE_MISSES if learning.wake else MAX_MISSES):
            self.learning = None
            return f"Let's try again another time. Say \"{again}\" to carry on.", False
        return say, True

    async def _begin(self, person: Person) -> tuple[str, bool]:
        self.learning = None
        try:
            known = (await self._call("GET", "info")).get("speakers") or []
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Penny voice: the app did not answer: %s", err)
            return "Sorry, my voice recognition isn't answering right now.", False
        have = next((int(s.get("samples") or 0) for s in known if s.get("id") == person.id), 0)
        if have >= SAMPLES:
            # Nobody can talk their way over a voice that is already known.
            return f"I already know {person.name}'s voice. To start over, forget it in Home Assistant first.", False
        self.learning = Learning(person, samples=have)
        start = f"Okay {person.name}, repeat {SAMPLES - have} sentences after me"
        return f"{start}, in your normal voice. Say: {SENTENCES[have]}.", True

    def _names(self, joiner: str) -> str:
        names = [p.name for p in self.people]
        return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {joiner} {names[-1]}"


class Listener:
    """Keeps a copy of one request's audio and asks the app about it."""

    def __init__(self, voice: PennyVoice) -> None:
        self._voice = voice
        self._pcm = bytearray()
        self._task: asyncio.Task[VoiceRun] | None = None
        learning = voice.active_learning()
        self._learning = learning if learning and learning.person else None
        self.wake = bool(self._learning and self._learning.wake)  # any sound will do, also when no words were understood

    async def copy(self, stream: AsyncIterable[bytes]) -> AsyncGenerator[bytes]:
        """Pass the audio on unchanged."""
        try:
            async for chunk in stream:
                if len(self._pcm) < MAX_SECONDS * RATE * WIDTH:
                    self._pcm += chunk
                yield chunk
        finally:
            # The person has finished: ask now, while the words are still being worked out.
            self._ask()

    def _ask(self) -> None:
        if self._task is None and self._learning is None and self._pcm and self._voice.app:
            self._task = self._voice.hass.async_create_background_task(
                self._voice._identify(bytes(self._pcm)), "penny voice: who is speaking"
            )

    def cancel(self) -> None:
        if self._task:
            self._task.cancel()

    async def result(self, text: str) -> VoiceRun:
        """Who said it. Never raises, and never holds up a request for long."""
        if self._learning is not None:
            if CANCEL.match(text):
                return VoiceRun(available=True, sample={"added": False, "reason": "cancelled"})
            if self.wake:
                return await self._voice._wake_sample(self._learning, bytes(self._pcm), text)
            return await self._voice._sample(self._learning, bytes(self._pcm))
        self._ask()
        if self._task is None:
            return VoiceRun()
        try:
            return await asyncio.wait_for(self._task, ANSWER_WAIT)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Penny voice: no answer from the app: %s", err or type(err).__name__)
        except Exception:  # noqa: BLE001 - who is speaking must never break the request itself
            _LOGGER.exception("Penny voice: could not tell who is speaking")
        return VoiceRun()


async def async_get_voice(hass: HomeAssistant) -> PennyVoice:
    """The one PennyVoice, loaded on first use (platforms may start before or after async_setup)."""
    if DATA not in hass.data:
        conf = await hass.async_add_executor_job(load_config, Path(hass.config.path(CONFIG_FILE)))
        hass.data.setdefault(DATA, PennyVoice(hass, conf))
    return hass.data[DATA]


async def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Set up the sensor and the service."""
    voice = await async_get_voice(hass)
    voice.stop()

    async def handle(call: ServiceCall) -> dict[str, Any]:
        action = call.data["action"]
        try:
            if action == "status":
                try:
                    app: Any = await voice._call("GET", "info")
                except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                    app = {"error": str(err) or type(err).__name__}
                return {"app": app, "recent": list(voice.recent)}
            if action == "calibrate":
                return await voice._call("POST", "calibrate")
            name = call.data.get("name")
            if action == "wake_samples":
                if name:
                    return {"name": name, "wav": await hass.async_add_executor_job(wake_samples.read, voice.wake_folder, name)}
                return {"samples": await hass.async_add_executor_job(wake_samples.listing, voice.wake_folder)}
            if action == "wake_delete":
                return {"deleted": await hass.async_add_executor_job(
                    wake_samples.delete, voice.wake_folder, name, call.data.get("person"))}
            person = voice.person(call.data.get("person"))
            if not person:
                raise ServiceValidationError(f"person: one of {', '.join(p.id for p in voice.people)}")
            return await voice._call("DELETE", f"speakers/{person.id}")
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            return {"error": str(err) or type(err).__name__}

    hass.services.async_register(
        DOMAIN,
        SERVICE,
        handle,
        schema=vol.Schema({
            vol.Required("action"): vol.In(("status", "calibrate", "forget", "wake_samples", "wake_delete")),
            vol.Optional("person"): cv.string,
            vol.Optional("name"): cv.string,
        }),
        supports_response=SupportsResponse.ONLY,
    )

    @callback
    def cleanup() -> None:
        voice.stop()
        hass.states.async_remove(SENSOR)
        hass.services.async_remove(DOMAIN, SERVICE)
        hass.data.pop(DATA, None)

    entry.async_on_unload(cleanup)
