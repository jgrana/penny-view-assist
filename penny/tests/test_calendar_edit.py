"""Tests for penny/calendar_edit.py inside a real Home Assistant core, with calendars like Home Assistant's Google ones."""

import datetime as dt
import os

import pytest
import yaml
from homeassistant.components.calendar import CalendarEvent
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from test_changes import DOMAIN, Entry, Talk, hass  # noqa: F401
from test_memory import _module

CALS = {"family": "calendar.family_x", "john": "calendar.john_x", "steph": "calendar.steph_x"}


class Cal:
    def __init__(self):
        self.events, self.n, self.lose, self.stuck = [], 0, False, False

    async def async_get_events(self, hass, start, end):  # noqa: F811
        return [e for e in self.events if e.start_datetime_local < end and e.end_datetime_local > start]

    async def async_create_event(self, dtstart, dtend, summary, description, location):
        self.n += 1
        if not self.lose:
            self.events.append(CalendarEvent(start=dtstart, end=dtend, summary=summary, description=description, location=location, uid=f"n{self.n}"))

    async def async_delete_event(self, uid):
        if self.stuck:
            raise HomeAssistantError("no")
        self.events = [e for e in self.events if e.uid != uid]


def at(days, hour, minute=0):
    return dt_util.start_of_local_day() + dt.timedelta(days=days, hours=hour, minutes=minute)


def ev(start, hours, summary, uid, **kw):
    return CalendarEvent(start=start, end=start + dt.timedelta(hours=hours), summary=summary, uid=uid, **kw)


@pytest.fixture
async def cals(hass, monkeypatch):  # noqa: F811
    _module("walks_copy")
    edit = _module("calendar_edit")
    monkeypatch.setattr(edit, "CHECK_WAIT", 0)
    all_ = {e: Cal() for e in CALS.values()}
    hass.data["calendar"] = type("C", (), {"get_entity": staticmethod(all_.get)})()
    all_["calendar.family_x"].events = [
        ev(at(1, 13), 1, "Eyebrow wax", "wax", location="Main St", description="Ask for Jo"),
        ev(at(1, 12), 2, "Rex's walk", "walk", description=edit.MARK),
        ev(at(3, 9), 1, "Swim class", "swim", rrule="FREQ=WEEKLY"),
        ev(at(2, 10), 1, "Dentist", "d1"), ev(at(9, 10), 1, "Dentist", "d2"),
    ]
    entry = Entry()
    edit.async_setup(hass, entry)
    yield {k: all_[v] for k, v in CALS.items()}
    for f in entry.unload:
        f()


async def call(hass, action, **kw):  # noqa: F811
    return await hass.services.async_call(DOMAIN, "penny_calendar", {"action": action, "calendars": CALS, **kw}, blocking=True, return_response=True)


def names(cal):
    return sorted(e.summary for e in cal.events)


async def test_move_and_put_back(hass, cals):  # noqa: F811
    r = await call(hass, "move", words="eyebrow wax", to="Steph")
    assert (r["from"], r["calendar"], r["done"]) == ("family", "steph", "move") and "1:00 PM to 2:00 PM" in r["when"]
    assert "Eyebrow wax" not in names(cals["family"])
    (moved,) = cals["steph"].events
    assert (moved.location, moved.description, moved.start) == ("Main St", "Ask for Jo", at(1, 13))
    assert (await call(hass, "undo"))["calendar"] == "family"
    assert "Eyebrow wax" in names(cals["family"]) and cals["steph"].events == []
    assert "nothing to undo" in (await call(hass, "undo"))["error"]


async def test_never_one_too_few(hass, cals):  # noqa: F811
    cals["steph"].lose = True
    assert "left alone" in (await call(hass, "move", words="eyebrow wax", to="steph"))["error"]
    assert "Eyebrow wax" in names(cals["family"])
    cals["steph"].lose, cals["family"].stuck = False, True
    assert "there twice" in (await call(hass, "move", words="eyebrow wax", to="steph"))["warning"]


async def test_already_there_is_not_doubled(hass, cals):  # noqa: F811
    cals["steph"].events = [ev(at(1, 13), 1, "Eyebrow wax", "hers", location="Main St")]
    await call(hass, "move", words="wax", to="steph")
    assert [e.uid for e in cals["steph"].events] == ["hers"] and "Eyebrow wax" not in names(cals["family"])
    await call(hass, "undo")  # puts the family one back and leaves hers alone
    assert [e.uid for e in cals["steph"].events] == ["hers"] and "Eyebrow wax" in names(cals["family"])


@pytest.mark.parametrize(("kw", "says"), [
    ({"words": "dentist"}, "More than one fits"), ({"words": "opera"}, "No event like that"), ({"words": "eyebrow tint"}, "closest"),
    ({"words": "swim"}, "repeats"), ({"words": "walk"}, "Sniffr"), ({}, "which event"),
    ({"words": "wax", "to": "family"}, "already on family"), ({"words": "wax", "to": "mars"}, "which calendar"),
    ({"words": "wax", "calendar": "mars"}, "calendars are"), ({"words": "wax", "day": "tomorrow"}, "YYYY-MM-DD")])
async def test_asks_instead_of_guessing(hass, cals, kw, says):  # noqa: F811
    before = {k: list(c.events) for k, c in cals.items()}
    assert says in (await call(hass, "move", **{"to": "steph", **kw}))["error"]
    assert before == {k: c.events for k, c in cals.items()}


async def test_change(hass, cals):  # noqa: F811
    day = f"{at(9, 0):%Y-%m-%d}"
    r = await call(hass, "change", words="dentist", day=day, new_start=f"{day} 15:30", new_title="Dentist (Alex)")
    assert "3:30 PM to 4:30 PM" in r["when"] and names(cals["family"]).count("Dentist") == 1
    r = await call(hass, "change", words="eyebrow", new_start=f"{at(4, 0):%Y-%m-%d}")
    assert "1:00 PM to 2:00 PM" in r["when"] and f"{at(4, 0):%A}" in r["when"]
    cals["john"].events = [CalendarEvent(start=at(5, 0).date(), end=at(6, 0).date(), summary="Trip", uid="t")]
    assert "all day" in (await call(hass, "change", words="trip", new_title="Big trip"))["when"]
    assert "end before it starts" in (await call(hass, "change", words="big trip", new_end=f"{at(1, 0):%Y-%m-%d}"))["error"]
    assert "what to change" in (await call(hass, "change", words="big trip"))["error"]


async def test_delete_waits_for_the_answer(hass, cals):  # noqa: F811
    assert "while talking" in (await call(hass, "delete", words="wax"))["error"]
    talk = Talk(hass)
    wax = lambda: call(hass, "delete", words="wax")  # noqa: E731

    async def twice():
        await wax()
        return await wax()

    assert "wait for the answer" in (await talk.say("delete the wax", twice))["error"]
    assert "did not say yes" in (await talk.say("no, leave it", wax))["error"]
    assert "Eyebrow wax" in names(cals["family"])
    assert (await talk.say("yes, delete it", wax))["deleted"] is True
    assert "Eyebrow wax" not in names(cals["family"])
    assert (await call(hass, "undo"))["event"] == "Eyebrow wax" and "Eyebrow wax" in names(cals["family"])


@pytest.mark.skipif("PENNY_CALENDAR_YAML" not in os.environ, reason="needs penny-ai's YAML")
async def test_the_real_script(hass, cals):  # noqa: F811
    conf = yaml.safe_load(open(os.environ["PENNY_CALENDAR_YAML"]))["script"]["penny_calendar_change"]
    seen = []

    async def handle(c):
        seen.append(c.data)
        return {"done": "move"}

    hass.services.async_register(DOMAIN, "penny_calendar", handle, supports_response=SupportsResponse.ONLY)
    assert await async_setup_component(hass, "script", {"script": {"penny_calendar_change": conf}})
    r = await hass.services.async_call("script", "penny_calendar_change", {"action": "move", "words": "wax", "to": "steph"}, blocking=True, return_response=True)
    assert r == {"done": "move"} and set(seen[0]["calendars"]) == {"family", "john", "steph"} and seen[0]["new_title"] == ""
