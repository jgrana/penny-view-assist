"""Penny: test herself, on the real house, without a sound.

Service `view_assist.penny_selftest` sends the requests of /config/view_assist/penny_tests.yaml (source: penny-ai
ha/penny_tests.yaml) through the voice pipeline as text. That is the path a spoken request takes after it has been
written down: the quick phrases first, then Claude with her tools. It checks what came back and puts the outcome in
sensor.penny_selftest: running, passed, failed (attributes: failed, retried, slowest, total, at ...).

A case is one turn, or several in one conversation (`turns`). What a turn can check:
    fast: true          answered by the house itself, not by Claude
    says / not_says     regular expressions the answer must / must not match (capitals don't matter)
    silent: true        she says nothing, because it wasn't meant for her (every other turn must say something)
    listens: true       she keeps listening for an answer
    card: true          a card is opened on the wall (script.penny_popup; it shows nothing while testing)
    tools / not_tools   what Claude used, by a part of the name
    max: 6              seconds
    words: 30           words in the answer; WORDS when nothing is said about it
    match: HassTurnOn   only looks up what the phrase would do, does nothing (`targets`: entities it must be about)
`group` picks cases: "fast" costs nothing, "claude" does, "writes" changes things and puts them back.

It waits while someone talks to Penny, doesn't start while a timer runs, and afterwards looks for things the tests left
behind: anything with the marker word in it is removed and counted as a failure. Test conversations stay out of the log.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from contextvars import ContextVar
from datetime import timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol
import yaml

from homeassistant.core import Context, HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.helpers import chat_session, config_validation as cv, entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_selftest"
SENSOR = "sensor.penny_selftest"
CASES = Path("view_assist") / "penny_tests.yaml"
POPUP = "script.penny_popup"
PIPELINE = "Penny"
TURN_TIMEOUT = 60
# She is heard, not read: about 25 seconds of talking, and nothing that only makes sense on a screen.
WORDS = 65
UNSPEAKABLE = re.compile(r"https?://|www\.|\*\*|^\s*[-*#|]\s|```|[{}<>]", re.M)
QUIET_WAIT = 90
# Never right, whatever the case says: these are lost at the next restart, or are heard in the whole house.
NEVER_TOOLS = ("schedule_command", "broadcast")

# Set while a test request runs: conversation_log.py leaves it out, conversation.py treats it as spoken.
TESTING: ContextVar[bool] = ContextVar("penny_selftest", default=False)


class Busy(Exception):
    """Somebody is using Penny."""


def load(path: Path) -> dict[str, Any]:
    """The cases file, checked: a typo in a check must not look like a pass."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    known = {"say", "fast", "says", "not_says", "silent", "listens", "card", "tools", "not_tools", "max", "words", "match", "targets"}
    for case in data.get("cases") or []:
        if "name" not in case or not ("say" in case or "turns" in case):
            raise ValueError(f"A case needs a name and say or turns: {case}")
        for turn in turns_of(case):
            if extra := set(turn) - known:
                raise ValueError(f"{case['name']}: unknown {', '.join(sorted(extra))}")
            for pattern in [*_list(turn.get("says")), *_list(turn.get("not_says"))]:
                re.compile(pattern)
    return data


def _list(value: Any) -> list[Any]:
    return [] if value is None else value if isinstance(value, list) else [value]


def turns_of(case: dict[str, Any]) -> list[dict[str, Any]]:
    if "turns" in case:
        return [t if isinstance(t, dict) else {"say": t} for t in case["turns"]]
    return [{k: v for k, v in case.items() if k not in ("name", "group")}]


def group_of(case: dict[str, Any]) -> str:
    return case.get("group") or ("fast" if all(t.get("fast") or t.get("match") for t in turns_of(case)) else "claude")


def problems(turn: dict[str, Any], got: dict[str, Any]) -> list[str]:
    """What is wrong with this answer, in words."""
    if got.get("error"):
        return [f"error: {got['error']}"]
    out, text = [], got.get("answer") or ""
    if "match" in turn:
        if got.get("intent") != turn["match"]:
            out.append(f"would do {got.get('intent') or 'nothing by itself'}, not {turn['match']}")
        if missing := [t for t in _list(turn.get("targets")) if t not in got.get("targets", [])]:
            out.append(f"not about {', '.join(missing)} but {', '.join(got.get('targets', [])) or 'nothing'}")
        return out
    if turn.get("silent"):
        if text.strip():
            out.append("should have stayed silent")
    elif not text.strip():
        out.append("said nothing")
    if "fast" in turn and bool(turn["fast"]) != got.get("local"):
        out.append("went to Claude" if turn["fast"] else "was answered without Claude")
    out += [f"answer lacks /{p}/" for p in _list(turn.get("says")) if not re.search(p, text, re.I | re.S)]
    out += [f"answer has /{p}/" for p in _list(turn.get("not_says")) if re.search(p, text, re.I | re.S)]
    if (n := len(text.split())) > (most := turn.get("words", WORDS)):
        out.append(f"{n} words, more than {most}")
    if bad := UNSPEAKABLE.search(text):
        out.append(f"can't be said aloud: {bad.group().strip()}")
    if "listens" in turn and bool(turn["listens"]) != bool(got.get("listens")):
        out.append("doesn't keep listening" if turn["listens"] else "keeps listening")
    if turn.get("card") and not got.get("card"):
        out.append("no card")
    used = got.get("tools") or []
    out += [f"didn't use {t}" for t in _list(turn.get("tools")) if not any(t in u for u in used)]
    out += [f"used {t}" for t in [*_list(turn.get("not_tools")), *NEVER_TOOLS] if any(t in u for u in used)]
    if (most := turn.get("max")) and got.get("seconds", 0) > most:
        out.append(f"took {got['seconds']} s, more than {most}")
    return out


class SelfTest:
    """Runs the cases one after the other."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.penny_selftest")
        self.task: asyncio.Task | None = None
        self.last: dict[str, Any] = {}

    async def start(self) -> None:
        self.last = await self.store.async_load() or {}
        self.show()

    @callback
    def show(self, running: dict[str, Any] | None = None) -> None:
        attrs = {"friendly_name": "Penny self-test", "icon": "mdi:clipboard-check-outline", **self.last, **(running or {})}
        state = "running" if running is not None else attrs.pop("outcome", "never run")
        attrs.pop("outcome", None)
        self.hass.states.async_set(SENSOR, state, attrs)

    # ---------------------------------------------------------------- the house around it

    @property
    def satellites(self) -> list[str]:
        return [s.entity_id for s in self.hass.states.async_all("assist_satellite")]

    async def quiet(self) -> None:
        """Wait until nobody is talking to Penny."""
        for _ in range(QUIET_WAIT):
            if all(self.hass.states.get(s).state in ("idle", "unavailable", "unknown") for s in self.satellites):
                return
            await asyncio.sleep(1)
        raise Busy("somebody was talking to Penny")

    async def _answer(self, domain: str, service: str, data: dict[str, Any]) -> dict[str, Any]:
        if not self.hass.services.has_service(domain, service):
            return {}
        return await self.hass.services.async_call(domain, service, data, blocking=True, return_response=True) or {}

    async def timers(self) -> list[dict[str, Any]]:
        found = (await self._answer(DOMAIN, "get_timers", {})).get("result")
        return found if isinstance(found, list) else []

    async def lists(self, conf: dict[str, Any]) -> dict[str, dict[str, str]]:
        """{list: {uid: title}} of the lists the tests may touch."""
        out = {}
        for entity in conf.get("lists") or []:
            if self.hass.states.get(entity):
                items = (await self._answer("todo", "get_items", {"entity_id": entity})).get(entity, {}).get("items", [])
                out[entity] = {i["uid"]: i.get("summary", "") for i in items if i.get("uid")}
        return out

    async def left_behind(self, conf: dict[str, Any], before: dict[str, dict[str, str]]) -> list[str]:
        """Remove what the tests left, by the marker word or because it is a new timer; returns what it was."""
        found, marker = [], str(conf.get("marker") or "").lower()
        for entity, items in (await self.lists(conf)).items():
            for uid, title in items.items():
                if marker and marker in title.lower() and uid not in before.get(entity, {}):
                    found.append(f"'{title}' on {entity}")
                    with contextlib.suppress(Exception):
                        await self.hass.services.async_call("todo", "remove_item", {"entity_id": entity, "item": uid}, blocking=True)
        for timer in await self.timers():
            found.append(f"a timer ({timer.get('name') or 'no name'})")
            await self._answer(DOMAIN, "cancel_timer", {"timer_id": timer["id"]})
        if marker:
            now = dt_util.now()
            for state in self.hass.states.async_all("calendar"):
                if state.entity_id not in (conf.get("calendars") or []):
                    continue
                got = await self._answer("calendar", "get_events", {
                    "entity_id": state.entity_id, "start_date_time": now.isoformat(),
                    "end_date_time": (now + timedelta(days=400)).isoformat()})
                found += [f"'{e['summary']}' on {state.entity_id}, please delete it" for e in got.get(state.entity_id, {}).get("events", [])
                          if marker in str(e.get("summary", "")).lower()]
        return found

    # ---------------------------------------------------------------- one request

    async def ask(self, text: str, conversation_id: str | None) -> dict[str, Any]:
        """One request through the voice pipeline, as text, from the wall."""
        from homeassistant.components.assist_pipeline import (  # noqa: PLC0415
            PipelineEventType,
            PipelineStage,
            async_get_pipelines,
        )
        from homeassistant.components.assist_pipeline.pipeline import PipelineInput, PipelineRun  # noqa: PLC0415

        pipeline = next((p for p in async_get_pipelines(self.hass) if p.name == PIPELINE), None)
        if pipeline is None:
            return {"error": f"there is no voice pipeline called {PIPELINE}"}
        got: dict[str, Any] = {"tools": []}

        @callback
        def on_event(event: Any) -> None:
            data = event.data or {}
            if event.type == PipelineEventType.INTENT_PROGRESS:
                for call in (data.get("chat_log_delta") or {}).get("tool_calls") or []:
                    got["tools"].append(getattr(call, "tool_name", None) or (call.get("tool_name") if isinstance(call, dict) else "") or "")
            elif event.type == PipelineEventType.INTENT_END:
                out = data["intent_output"]
                got.update(
                    answer=((out["response"].get("speech") or {}).get("plain") or {}).get("speech") or "",
                    local=bool(data.get("processed_locally")), listens=bool(out.get("continue_conversation")),
                )
                if out["response"].get("response_type") == "error" and not got["local"]:
                    got["error"] = got["answer"] or "error"
            elif event.type == PipelineEventType.ERROR:
                got["error"] = data.get("message") or data.get("code")

        device = next((e.device_id for s in self.satellites if (e := er.async_get(self.hass).async_get(s)) and e.device_id), None)
        popup = self.hass.states.get(POPUP)
        shown = popup and popup.attributes.get("last_triggered")
        began = time.monotonic()
        with chat_session.async_get_chat_session(self.hass, conversation_id, context=Context()) as session:
            got["conversation_id"] = session.conversation_id
            run = PipelineRun(self.hass, context=Context(), pipeline=pipeline, start_stage=PipelineStage.INTENT,
                              end_stage=PipelineStage.INTENT, event_callback=on_event)
            request = PipelineInput(run=run, session=session, intent_input=text, device_id=device)
            try:
                async with asyncio.timeout(TURN_TIMEOUT):
                    await request.validate()
                    await request.execute()
            except TimeoutError:
                got["error"] = f"no answer in {TURN_TIMEOUT} seconds"
        got["seconds"] = round(time.monotonic() - began, 1)
        popup = self.hass.states.get(POPUP)
        got["card"] = bool(popup and popup.attributes.get("last_triggered") != shown)
        if "answer" not in got and "error" not in got:
            got["error"] = "no answer"
        return got

    async def look_up(self, text: str) -> dict[str, Any]:
        """What the house would do with this phrase, without doing it."""
        from homeassistant.components import conversation  # noqa: PLC0415
        from homeassistant.components.conversation.agent_manager import get_agent_manager  # noqa: PLC0415

        agent = get_agent_manager(self.hass).default_agent
        found = await agent.async_debug_recognize(conversation.ConversationInput(
            text=text, context=Context(), conversation_id=None, device_id=None, satellite_id=None,
            language=self.hass.config.language, agent_id=agent.entity_id))
        if not found or not found.get("match"):
            return {"intent": None, "targets": []}
        return {"intent": (found.get("intent") or {}).get("name") or found.get("source"), "targets": list(found.get("targets") or {})}

    async def run_case(self, case: dict[str, Any]) -> dict[str, Any]:
        """{} when it is fine, else what went wrong; always the slowest answer."""
        conversation_id, slowest = None, 0.0
        for turn in turns_of(case):
            await self.quiet()
            try:
                got = await (self.look_up(turn["say"]) if "match" in turn else self.ask(turn["say"], conversation_id))
            except Busy:
                raise
            except Exception as err:  # noqa: BLE001  one broken case must not stop the others
                _LOGGER.exception("Penny self-test: %s", case["name"])
                got = {"error": f"{type(err).__name__}: {err}"}
            conversation_id = got.get("conversation_id") or conversation_id
            slowest = max(slowest, got.get("seconds", 0.0))
            if wrong := problems(turn, got):
                return {"name": case["name"], "said": turn["say"], "wrong": wrong, "answer": (got.get("answer") or "")[:300],
                        "tools": got.get("tools") or [], "seconds": slowest}
        return {"seconds": slowest}

    # ---------------------------------------------------------------- all of them

    async def run(self, conf: dict[str, Any], cases: list[dict[str, Any]], group: str) -> None:
        TESTING.set(True)
        began, failed, retried, times, note = time.monotonic(), [], [], [], None
        progress = {"group": group, "total": len(cases), "done": 0}
        self.show(progress)
        before = await self.lists(conf)
        try:
            for n, case in enumerate(cases):
                result = await self.run_case(case)
                if "wrong" in result and group_of(case) == "claude":
                    # Claude words things differently each time: only what fails twice is a failure.
                    first, result = result, await self.run_case(case)
                    if "wrong" not in result:
                        retried.append({"name": case["name"], "wrong": first["wrong"], "answer": first["answer"]})
                times.append((result["seconds"], case["name"]))
                if "wrong" in result:
                    failed.append(result)
                self.show({**progress, "done": n + 1, "failed": failed})
        except Busy as err:
            note = f"Stopped after {len(times)} of {len(cases)}: {err}."
        except asyncio.CancelledError:
            note = f"Stopped by hand after {len(times)} of {len(cases)}."
            raise
        finally:
            if left := await self.left_behind(conf, before):
                failed.append({"name": "Cleaning up", "said": "", "wrong": [f"left behind: {x}" for x in left], "answer": "", "tools": [], "seconds": 0})
            claude = [s for (s, _), c in zip(times, cases, strict=False) if group_of(c) != "fast"]
            self.last = {
                "outcome": "failed" if failed else "stopped" if note else "passed", "at": dt_util.now().isoformat(timespec="seconds"),
                "group": group, "total": len(cases), "done": len(times), "failed": failed, "retried": retried, "note": note,
                "slowest": [f"{name}: {s} s" for s, name in sorted(times, reverse=True)[:5]],
                "claude_average": round(sum(claude) / len(claude), 1) if claude else None, "minutes": round((time.monotonic() - began) / 60, 1),
            }
            await self.store.async_save(self.last)
            self.show()
            self.hass.bus.async_fire("penny_selftest_done", {k: self.last[k] for k in ("outcome", "group", "total", "done", "note")} | {"failed": [f["name"] for f in failed]})

    async def handle(self, call: ServiceCall) -> dict[str, Any]:
        if call.data["action"] == "stop":
            if self.task and not self.task.done():
                self.task.cancel()
                return {"stopped": True}
            return {"stopped": False}
        if self.task and not self.task.done():
            return {"started": False, "why": "It is already running."}
        try:
            conf = await self.hass.async_add_executor_job(load, Path(self.hass.config.path(str(CASES))))
        except (OSError, ValueError, re.error, yaml.YAMLError) as err:
            return {"started": False, "why": f"The cases can't be read: {err}"}
        group, only = call.data["group"], call.data.get("only")
        cases = [c for c in conf.get("cases") or []
                 if (group == "all" or group_of(c) == group or (group == "weekly" and group_of(c) != "writes"))
                 and (not only or re.search(only, c["name"], re.I))]
        if not cases:
            return {"started": False, "why": "No case fits."}
        if await self.timers():
            return {"started": False, "why": "A timer is running, and the tests would cancel it."}
        self.task = self.hass.async_create_background_task(self.run(conf, cases, group), "penny_selftest")
        return {"started": True, "cases": len(cases)}


async def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Register the service and show the last outcome."""
    test = SelfTest(hass)
    await test.start()
    hass.services.async_register(DOMAIN, SERVICE, test.handle, schema=vol.Schema({
        vol.Optional("action", default="run"): vol.In(("run", "stop")),
        vol.Optional("group", default="weekly"): vol.In(("fast", "claude", "writes", "weekly", "all")),
        vol.Optional("only"): cv.string,
    }), supports_response=SupportsResponse.OPTIONAL)

    @callback
    def stop() -> None:
        if test.task:
            test.task.cancel()
        hass.services.async_remove(DOMAIN, SERVICE)

    entry.async_on_unload(stop)
