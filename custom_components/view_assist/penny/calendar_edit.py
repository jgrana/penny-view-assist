"""Penny: move, change and delete calendar events by voice.

Home Assistant's own actions can only add events. Service `view_assist.penny_calendar` (returns a response):
    calendars -> {name: entity} the calendars Penny may touch (set by the script in penny-ai ha/penny_calendar.yaml,
                 not by Claude)
    action: move   -> words, day, calendar (where it is now), to
            change -> words, day, calendar, new_title, new_start, new_end, new_location
            delete -> the same words; the first call only reads it back, a second one after the person's answer deletes
            undo   -> puts back the last thing changed this way

Google has no "move" here, so a move is: add it to the other calendar, read that calendar back, and only then delete the
original. If anything goes wrong on the way there is one event too many, never one too few. Every event that is removed
is kept for 30 days (Home Assistant storage), so it can be put back. Repeating events and the dog walks are left alone.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant.components.calendar import DOMAIN as CALENDAR, CalendarEvent
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from .changes import confirm_problem, user_turns
from .walks_copy import MARK

_LOGGER = logging.getLogger(__name__)
SERVICE = "penny_calendar"
KEEP = 50
KEEP_DAYS = 30
ASK_TTL = 600  # seconds a delete waits for its answer
AHEAD = 400  # days searched when no day is given
CHECKS, CHECK_WAIT = 4, 1.5
NOTE = "Guests and reminders are not carried over; mention it only if the event had guests."


class Refused(Exception):
    """Nothing was changed; the text says why, for Penny to pass on."""


def _when(e: CalendarEvent) -> str:
    if not isinstance(e.start, dt.datetime):
        last = e.end - dt.timedelta(days=1)
        return e.start.strftime("%A, %B %-d") + (last.strftime(" to %A, %B %-d") if last > e.start else "") + ", all day"
    s, f = e.start_datetime_local, e.end_datetime_local
    return f"{s:%A, %B %-d, %-I:%M %p} to {f:%-I:%M %p}" if s.date() == f.date() else f"{s:%A, %B %-d, %-I:%M %p} to {f:%A, %B %-d, %-I:%M %p}"


def _pack(e: CalendarEvent) -> dict[str, Any]:
    return {"summary": e.summary, "start": e.start.isoformat(), "end": e.end.isoformat(), "description": e.description or "", "location": e.location or ""}


def _date(value: str) -> dt.date | dt.datetime:
    if len(value) <= 10:
        return dt.date.fromisoformat(value)
    return dt_util.as_local(dt.datetime.fromisoformat(value))


def _unpack(d: dict[str, Any]) -> CalendarEvent:
    return CalendarEvent(start=_date(d["start"]), end=_date(d["end"]), summary=d["summary"],
                         description=d["description"] or None, location=d["location"] or None)


def _same(a: CalendarEvent, b: CalendarEvent) -> bool:
    return (a.start, a.end, a.summary, a.location or "") == (b.start, b.end, b.summary, b.location or "")


def pick(found: list[tuple[str, CalendarEvent]], words: str) -> tuple[list[tuple[str, CalendarEvent]], bool]:
    """(the events these words mean, whether all the words fit). Without a full match: the closest ones, only to ask about."""
    want = {w for w in re.findall(r"[^\W_]{2,}", words.lower()) if w not in ("the", "my", "our", "event", "appointment", "an")}
    if not want:
        return found, True
    scored = [(sum(w in f"{e.summary} {e.location or ''}".lower() for w in want), n, e) for n, e in found]
    best = max((s for s, _, _ in scored), default=0)
    return [(n, e) for s, n, e in scored if best and s == best], best == len(want)


def changed(e: CalendarEvent, d: dict[str, str]) -> CalendarEvent:
    """The event with the new title, times or place."""
    start, end = e.start, e.end
    try:
        if raw := d["new_start"].replace("T", " ").strip():
            day = dt.date.fromisoformat(raw[:10])
            if not isinstance(start, dt.datetime):
                if len(raw) > 10:  # an all-day event gets a time
                    start = dt.datetime.fromisoformat(raw[:16]).replace(tzinfo=dt_util.get_default_time_zone())
                    end = start + dt.timedelta(hours=1)
                else:
                    start, end = day, day + (e.end - e.start)
            else:
                at = dt.time.fromisoformat(raw[11:16]) if len(raw) > 10 else e.start_datetime_local.time()
                start = dt.datetime.combine(day, at, dt_util.get_default_time_zone())
                end = start + (e.end - e.start)
        if raw := d["new_end"].replace("T", " ").strip():
            end = (dt.datetime.fromisoformat(raw[:16]).replace(tzinfo=dt_util.get_default_time_zone()) if isinstance(start, dt.datetime)
                   else dt.date.fromisoformat(raw[:10]) + dt.timedelta(days=1))
    except ValueError:
        raise Refused("Give new times as YYYY-MM-DD HH:MM, or YYYY-MM-DD to keep the time of day.") from None
    if end <= start:
        raise Refused("It would end before it starts.")
    return CalendarEvent(start=start, end=end, summary=d["new_title"].strip() or e.summary, description=e.description,
                         location=d["new_location"].strip() or e.location)


class Editor:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store = Store(hass, 1, f"{DOMAIN}.penny_calendar", private=True)
        self.lock = asyncio.Lock()
        self.asked: dict[str, dict[str, Any]] = {}  # deletes that were read back, by event

    def _entity(self, entity_id: str) -> Any:
        component = self.hass.data.get(CALENDAR)
        if not (entity := component.get_entity(entity_id) if component else None):
            raise Refused("That calendar isn't available right now.")
        return entity

    async def _read(self, entity_id: str, start: dt.datetime, end: dt.datetime) -> list[CalendarEvent]:
        return await self._entity(entity_id).async_get_events(self.hass, start, end)

    async def _around(self, entity_id: str, e: CalendarEvent) -> list[CalendarEvent]:
        return await self._read(entity_id, e.start_datetime_local - dt.timedelta(days=1), e.end_datetime_local + dt.timedelta(days=1))

    async def _find(self, calendars: dict[str, str], d: dict[str, str]) -> tuple[str, CalendarEvent]:
        where = d["calendar"].strip().lower()
        if where and where not in calendars:
            raise Refused(f"The calendars are: {', '.join(calendars)}.")
        if not d["words"].strip() and not d["day"].strip():
            raise Refused("Say which event.")
        now = dt_util.now()
        if day := d["day"].strip()[:10]:
            try:
                start = dt_util.start_of_local_day(dt.date.fromisoformat(day))
            except ValueError:
                raise Refused("Give the day as YYYY-MM-DD.") from None
            end = start + dt.timedelta(days=1)
        else:
            start, end = now, now + dt.timedelta(days=AHEAD)
        found: list[tuple[str, CalendarEvent]] = []
        for name, entity_id in calendars.items():
            if not where or name == where:
                found += [(name, e) for e in await self._read(entity_id, start, end)]
        hits, sure = pick(found, d["words"])
        if not hits:
            raise Refused("No event like that" + (" on that day." if day else " coming up.") + " Look it up with the calendar tools, then try its exact words and day.")
        # "Move it to Steph's": a copy that is on Steph's already isn't the one that is meant.
        to = d["to"].strip().lower()
        if to and not where and (rest := [h for h in hits if h[0] != to]):
            hits = rest
        if len(hits) > 1 or not sure:
            hits.sort(key=lambda h: h[1].start_datetime_local)
            raise Refused(("More than one fits." if sure else "Nothing fits exactly; these are the closest.") + " Ask which one, then try again with its day and calendar: "
                          + "; ".join(f"{e.summary}, {_when(e)} ({n})" for n, e in hits[:6]))
        name, e = hits[0]
        if e.recurrence_id or e.rrule:
            raise Refused(f"{e.summary} repeats. Repeating events can only be changed in Google Calendar.")
        if MARK in (e.description or ""):
            raise Refused("The dog walks come from Sniffr. Change them there and the calendar follows.")
        if not e.uid:
            raise Refused("That event can't be changed from here.")
        return name, e

    async def _put(self, entity_id: str, e: CalendarEvent) -> bool:
        """Make sure this event is on the calendar. False if it already was. Raises Refused if it can't be seen there afterwards."""
        if any(_same(x, e) for x in await self._around(entity_id, e)):
            return False
        await self._entity(entity_id).async_create_event(
            dtstart=e.start, dtend=e.end, summary=e.summary, description=e.description, location=e.location)
        for n in range(CHECKS):
            if any(_same(x, e) for x in await self._around(entity_id, e)):
                return True
            if n < CHECKS - 1:
                await asyncio.sleep(CHECK_WAIT)
        raise Refused("The new one may not have been saved, so the old one was left alone. Check the calendar: it could be there twice.")

    async def _swap(self, op: str, names: dict[str, str], source: str, old: CalendarEvent, target: str, new: CalendarEvent) -> str | None:
        """New one first, then the old one goes. Returns a warning if the old one is still there."""
        added = await self._put(names[target], new)
        log = await self._log()
        log.append({"op": op, "at": dt_util.utcnow().isoformat(), "calendar": names[source], "event": _pack(old),
                    "now": {"calendar": names[target], "event": _pack(new)} if added else None})
        await self.store.async_save({"log": log})
        try:
            await self._entity(names[source]).async_delete_event(old.uid)
        except Exception as err:  # noqa: BLE001 - the calendar library has its own errors
            _LOGGER.warning("Penny calendar: the old event is still there (%s)", type(err).__name__)
            return f"The old one on {source} could not be removed, so it is there twice. Someone has to delete that one."
        return None

    async def _log(self) -> list[dict[str, Any]]:
        since = dt_util.utcnow() - dt.timedelta(days=KEEP_DAYS)
        log = (await self.store.async_load() or {}).get("log", [])
        return [r for r in log if (dt_util.parse_datetime(r["at"]) or since) > since][-KEEP + 1:]

    async def run(self, action: str, calendars: dict[str, str], d: dict[str, str], ask: tuple[str, int, str] | None) -> dict[str, Any]:
        if action == "undo":
            return await self._undo(calendars)
        name, e = await self._find(calendars, d)
        if action == "delete":
            return await self._delete(calendars, name, e, ask)
        target = d["to"].strip().lower() if action == "move" else name
        if target not in calendars:
            raise Refused(f"Say which calendar to move it to: {', '.join(calendars)}.")
        new = changed(e, d)
        if target == name and _same(new, e):
            raise Refused(f"It is already on {name}." if action == "move" else "Say what to change: title, start, end or place.")
        warning = await self._swap(action, calendars, name, e, target, new)
        return {"done": action, "event": new.summary, "when": _when(new), "was": _when(e), "from": name, "calendar": target,
                "note": NOTE, **({"warning": warning} if warning else {})}

    async def _delete(self, calendars: dict[str, str], name: str, e: CalendarEvent, ask: tuple[str, int, str] | None) -> dict[str, Any]:
        if ask is None:
            raise Refused("Deleting only works while talking, because Penny has to ask first.")
        conversation_id, turns, last = ask
        key = f"{calendars[name]} {e.uid}"
        now = dt_util.utcnow().timestamp()
        self.asked = {k: v for k, v in self.asked.items() if now - v["at"] < ASK_TTL}
        asked = self.asked.get(key)
        if not asked or asked["conversation_id"] != conversation_id:
            self.asked[key] = {"at": now, "conversation_id": conversation_id, "turns": turns}
            return {"deleted": False, "event": e.summary, "when": _when(e), "calendar": name,
                    "next": "Not deleted yet. Say the event and its day, ask if it should be deleted, and wait for the answer. If yes, call this again."}
        if problem := confirm_problem(asked, conversation_id, turns, last):
            raise Refused(problem.replace("Not sent.", "Not deleted.").replace("the request back", "the event back"))
        del self.asked[key]
        log = await self._log()
        log.append({"op": "delete", "at": dt_util.utcnow().isoformat(), "calendar": calendars[name], "event": _pack(e), "now": None})
        await self.store.async_save({"log": log})
        await self._entity(calendars[name]).async_delete_event(e.uid)
        return {"deleted": True, "event": e.summary, "when": _when(e), "calendar": name, "note": "It can be put back with undo."}

    async def _undo(self, calendars: dict[str, str]) -> dict[str, Any]:
        log = await self._log()
        if not log:
            raise Refused("There is nothing to undo.")
        r = log[-1]
        names = {v: k for k, v in calendars.items()}
        if r["calendar"] not in names or (r["now"] and r["now"]["calendar"] not in names):
            raise Refused("That calendar isn't one Penny can change any more.")
        old = _unpack(r["event"])
        await self._put(r["calendar"], old)
        await self.store.async_save({"log": log[:-1]})
        warning = None
        if r["now"]:
            new = _unpack(r["now"]["event"])
            there = next((x for x in await self._around(r["now"]["calendar"], new) if _same(x, new) and x.uid), None)
            if there:
                await self._entity(r["now"]["calendar"]).async_delete_event(there.uid)
            else:
                warning = "The changed one was not found, so check that it isn't there twice."
        return {"done": "undo", "event": old.summary, "when": _when(old), "calendar": names[r["calendar"]], **({"warning": warning} if warning else {})}


def _asking(hass: HomeAssistant) -> tuple[str, int, str] | None:
    from homeassistant.components.conversation.chat_log import current_chat_log  # noqa: PLC0415

    if not (log := current_chat_log.get()):
        return None
    return (log.conversation_id, *user_turns(log))


@callback
def async_setup(hass: HomeAssistant, entry: Any) -> None:
    editor = Editor(hass)
    text = ("words", "day", "calendar", "to", "new_title", "new_start", "new_end", "new_location")

    async def handle(call: ServiceCall) -> dict[str, Any]:
        ask = _asking(hass)
        async with editor.lock:
            try:
                return await editor.run(call.data["action"], {k.lower(): v for k, v in call.data["calendars"].items()},
                                        {k: call.data.get(k) or "" for k in text}, ask)
            except Refused as err:
                return {"error": str(err)}
            except Exception as err:  # noqa: BLE001 - the calendar library has its own errors; say it plainly
                _LOGGER.warning("Penny calendar: %s failed (%s: %s)", call.data["action"], type(err).__name__, err)
                return {"error": "The calendar had a problem. Look at it again before saying whether anything changed."}

    hass.services.async_register(DOMAIN, SERVICE, handle, schema=vol.Schema({
        vol.Required("action"): vol.In(("move", "change", "delete", "undo")),
        vol.Required("calendars"): {cv.string: cv.entity_id},
        **{vol.Optional(k): vol.Any(None, cv.string) for k in text},
    }), supports_response=SupportsResponse.ONLY)
    entry.async_on_unload(lambda: hass.services.async_remove(DOMAIN, SERVICE))
