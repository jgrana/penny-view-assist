"""Penny: to-dos with a real due date, set by voice.

Home Assistant's own "add to a list" command knows a name and nothing else, so "call the plumber on Friday" became a to-do
with Friday in its name. This stands in front of that command (HassListAddItem, which both Claude and Home Assistant's own
sentences use) and gives it a `due`. With the name of a to-do that is already on the list, it changes that one's day.

When no `due` is given, a day at the end of the words counts ("call the plumber by Friday"), but only on lists that have due
dates, and never on groceries. A day after "for", "every" and the like stays in the name: it says what, not when.

Service `view_assist.penny_todo` (list, item, due; returns item, due, say) does the same for automations.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
from typing import Any

import probatio
import voluptuous as vol

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.components.todo.const import DATA_COMPONENT, DOMAIN as TODO
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, intent
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from ..const import DOMAIN

SERVICE = "penny_todo"
INTENT = "HassListAddItem"
GROCERY = "todo.shopping_list"
NONE = ("none", "never", "any time", "anytime")
DESCRIPTION = (
    "Add an item to a to-do list, or change when one is due. item: only what to do, never the day. When a day was said, put it in "
    "due. To set or change the day of a to-do that is already on the list, call this with its exact name as it is on the list and "
    "the new due; due \"none\" takes the day away."
)
DUE = "When it is due: YYYY-MM-DD, or YYYY-MM-DD HH:MM if a time was said. Leave out when no day was said."

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
# Before a day these make it part of the name: "plan dinner for Friday", "take out the bins every Monday".
KEEP = r"(?<!\bfor)(?<!\bevery)(?<!\beach)(?<!\bafter)(?<!\buntil)(?<!\btill)(?<!\bfrom)(?<!\bsince)(?<!\bof)(?<!\bblack)(?<!\bgood)(?<!\blast)(?<!\band)(?<!\bor)(?<!\bto)(?<!\bbefore)(?<!\babout)"
DAY_AT_END = re.compile(
    KEEP + r"[\s,]+(?:(?:that(?:'s| is) )?due |by |on )?(?:on |by )?"
    r"(?:(?P<near>today|tonight|tomorrow)"
    r"|(?P<which>this |next )?(?P<weekday>" + "|".join(WEEKDAYS) + r")"
    r"|(?P<month>" + "|".join(MONTHS) + r") (?:the )?(?P<day>\d{1,2})(?:st|nd|rd|th)?)[.!]?$", re.IGNORECASE)


class BadDue(ValueError):
    """The day makes no sense; the text says why."""


def split_day(words: str, today: dt.date) -> tuple[str, dt.date | None]:
    """The words without the day at their end, and that day."""
    if not (m := DAY_AT_END.search(words)) or not (rest := words[: m.start()].strip(" ,")):
        return words, None
    if near := m["near"]:
        return rest, today + dt.timedelta(days=near.lower() == "tomorrow")
    if weekday := m["weekday"]:
        ahead = (WEEKDAYS.index(weekday.lower()) - today.weekday()) % 7
        if (m["which"] or "").strip().lower() == "next":
            # People differ on "next Friday": here it is the one in next week, Monday to Sunday.
            ahead = 7 - today.weekday() + WEEKDAYS.index(weekday.lower())
        return rest, today + dt.timedelta(days=ahead)
    try:
        day = dt.date(today.year, MONTHS.index(m["month"].lower()) + 1, int(m["day"]))
        return rest, day if day >= today else day.replace(year=today.year + 1)
    except ValueError:  # February 30
        return words, None


def parse_due(value: str, now: dt.datetime) -> dt.date | dt.datetime | None:
    """A day, a day with a time, or None for no day."""
    value = value.strip()
    if value.lower() in NONE:
        return None
    try:
        if len(value) <= 10:
            due: dt.date | dt.datetime = dt.date.fromisoformat(value)
        else:
            due = dt.datetime.fromisoformat(value.replace(" ", "T", 1))
            due = due.replace(tzinfo=now.tzinfo) if due.tzinfo is None else due.astimezone(now.tzinfo)
    except ValueError:
        raise BadDue("Nothing was saved. Give due as YYYY-MM-DD or YYYY-MM-DD HH:MM.") from None
    if (due.date() if isinstance(due, dt.datetime) else due) < now.date():
        raise BadDue(f"Nothing was saved: that day is over. Today is {now:%A %Y-%m-%d}.")
    return due


def spoken(due: dt.date | dt.datetime, today: dt.date) -> str:
    """How Penny says it."""
    day = due.date() if isinstance(due, dt.datetime) else due
    text = {0: "today", 1: "tomorrow"}.get((day - today).days) or f"{day:%A, %B} {day.day}"
    return f"{text} at {due:%-I:%M %p}".replace(":00 ", " ") if isinstance(due, dt.datetime) else text


async def save(entity: TodoListEntity, words: str, due: str | None) -> dict[str, Any]:
    """Add it, or change the day of the one that is there."""
    now = dt_util.now()
    features = entity.supported_features or 0
    dated = bool(features & TodoListEntityFeature.SET_DUE_DATE_ON_ITEM) and entity.entity_id != GROCERY
    name = words.strip()
    when: dt.date | dt.datetime | None = None
    if due is not None and due.strip():
        when = parse_due(due, now)
        if when and not dated:
            raise BadDue("Nothing was saved: this list has no due dates. Add it without one.")
        if isinstance(when, dt.datetime) and not features & TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM:
            when = when.date()
    open_items = [i for i in entity.todo_items or () if i.status == TodoItemStatus.NEEDS_ACTION]
    given = due is not None and bool(due.strip())
    there = next((i for i in open_items if (i.summary or "").casefold() == name.casefold()), None)
    if dated and not given and there is None:
        name, when = split_day(name, now.date())
        given = when is not None
        there = next((i for i in open_items if (i.summary or "").casefold() == name.casefold()), None)
    name = name[:1].upper() + name[1:]
    if given and dated and there is not None:
        await entity.async_update_todo_item(dataclasses.replace(there, due=when))
        say = f"{there.summary} is now due {spoken(when, now.date())}." if when else f"{there.summary} has no due date any more."
        return {"item": there.summary, "due": when.isoformat() if when else None, "changed": True, "say": say}
    await entity.async_create_todo_item(TodoItem(summary=name, status=TodoItemStatus.NEEDS_ACTION, due=when))
    return {"item": name, "due": when.isoformat() if when else None, "changed": False,
            "say": f"Added {name}{f', due {spoken(when, now.date())}' if when else ''}."}


class AddWithDue(intent.IntentHandler):
    """Home Assistant's "add to a list", with a due date."""

    intent_type = INTENT
    description = DESCRIPTION
    slot_schema = {
        probatio.Required("item"): intent.non_empty_string,
        probatio.Required("name", description="The list"): intent.non_empty_string,
        probatio.Optional("due", description=DUE): cv.string,
    }

    def __init__(self, original: intent.IntentHandler) -> None:
        """Keep the original, to put it back."""
        self.original = original
        self.platforms = original.platforms

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Find the list and save."""
        hass = intent_obj.hass
        slots = self.async_validate_slots(intent_obj.slots)
        name = slots["name"]["value"]
        wanted = intent.MatchTargetsConstraints(name=name, domains=[TODO], assistant=intent_obj.assistant)
        match = intent.async_match_targets(hass, wanted)
        if not match.is_match:
            raise intent.MatchFailedError(result=match, constraints=wanted)
        entity = hass.data[DATA_COMPONENT].get_entity(match.states[0].entity_id)
        if entity is None:
            raise intent.IntentHandleError(f"No to-do list: {name}", "list_not_found")
        try:
            done = await save(entity, slots["item"]["value"], slots.get("due", {}).get("value"))
        except BadDue as err:
            raise intent.IntentHandleError(str(err), "bad_due") from err
        response = intent_obj.create_response()
        response.async_set_speech(done["say"])
        response.async_set_results([intent.IntentResponseTarget(
            type=intent.IntentResponseTargetType.ENTITY, name=name, id=entity.entity_id)])
        return response


@callback
def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """The service at once; the command when Home Assistant has registered its own."""

    async def handle(call: ServiceCall) -> dict[str, Any]:
        component = hass.data.get(DATA_COMPONENT)
        entity = component.get_entity(call.data["list"]) if component else None
        if entity is None:
            raise ServiceValidationError("That to-do list isn't available.")
        try:
            return await save(entity, call.data["item"], call.data.get("due"))
        except BadDue as err:
            raise ServiceValidationError(str(err)) from err

    hass.services.async_register(DOMAIN, SERVICE, handle, schema=vol.Schema({
        vol.Required("list"): cv.entity_id,
        vol.Required("item"): vol.All(cv.string, vol.Strip, vol.Length(min=1)),
        vol.Optional("due"): cv.string,
    }), supports_response=SupportsResponse.OPTIONAL)

    @callback
    def stand_in(_hass: HomeAssistant) -> None:
        handlers = hass.data.get(intent.DATA_KEY) or {}
        original = handlers.get(INTENT)
        if original is not None and not isinstance(original, AddWithDue):
            handlers[INTENT] = AddWithDue(original)

    entry.async_on_unload(async_at_started(hass, stand_in))

    @callback
    def cleanup() -> None:
        hass.services.async_remove(DOMAIN, SERVICE)
        handlers = hass.data.get(intent.DATA_KEY) or {}
        if isinstance(handler := handlers.get(INTENT), AddWithDue):
            handlers[INTENT] = handler.original

    entry.async_on_unload(cleanup)
