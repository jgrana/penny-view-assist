"""Penny: copy the dog walks onto a calendar people see on their phones (a Google calendar, through Home Assistant).

Switched on by /config/view_assist/penny_walks.yaml (`copy_to: calendar.x`). Every copy carries MARK in its description,
and only events with that mark are ever changed or deleted. Only walks that aren't over are touched, so the past stays
as a record. A walk has to be missing from two reads in a row before its copy goes, in case Sniffr has a bad moment.
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Any

import yaml

from homeassistant.components.calendar import DOMAIN as CALENDAR, CalendarEvent
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
CONFIG_FILE = "view_assist/penny_walks.yaml"
DEFAULT_CONFIG = """\
# Also put the dog walks on another calendar (for phones), for example: copy_to: calendar.family
# Leave it empty to keep them on the wall only. Penny only ever changes events she added herself.
copy_to: ""
"""
MARK = "Added by Penny from Sniffr. Changes here are undone; change the walk in Sniffr."


def load_target(path: Path) -> str:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return ""
    return str(data.get("copy_to") or "").strip() if isinstance(data, dict) else ""


def _key(e: CalendarEvent) -> tuple[Any, ...]:
    return (e.start_datetime_local, e.end_datetime_local, e.summary)


class Copier:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._gone: set[str] = set()  # copies that were already unwanted at the last read
        self.status = "off"

    async def sync(self, target: str, walks: list[CalendarEvent], now: dt.datetime, days: int) -> None:
        """Make the copies on `target` match `walks`."""
        if not target:
            self.status = "off"
            return
        component = self.hass.data.get(CALENDAR)
        entity = component.get_entity(target) if component else None
        if entity is None:
            self.status = f"{target} not found"
            return
        try:
            # Raises when the calendar hasn't been read yet, so a restart can't lead to doubles.
            there = await entity.async_get_events(self.hass, now, now + dt.timedelta(days=days + 1))
            spare = [e for e in there if MARK in (e.description or "") and e.end_datetime_local > now]
            missing = []
            for walk in (w for w in walks if w.end_datetime_local > now):
                same = next((e for e in spare if _key(e) == _key(walk)), None)
                if same:
                    spare.remove(same)
                else:
                    missing.append(walk)
            for walk in missing:
                await entity.async_create_event(
                    dtstart=walk.start_datetime_local, dtend=walk.end_datetime_local, summary=walk.summary,
                    description=f"{walk.description}\n\n{MARK}")
            unwanted = {e.uid: e for e in spare if e.uid}
            # A copy whose walk only got a new name or time is replaced at once: its day still has a walk.
            replaced = {w.start_datetime_local.date() for w in missing}
            removed = 0
            for uid, event in unwanted.items():
                if uid in self._gone or event.start_datetime_local.date() in replaced:
                    await entity.async_delete_event(uid)
                    removed += 1
            self._gone = set(unwanted)
            self.status = "ok"
            if missing or removed:
                _LOGGER.info("Dog walks: %s added to and %s removed from %s", len(missing), removed, target)
        except Exception as err:  # noqa: BLE001 - the calendar's own library has its own errors; the walks must go on
            _LOGGER.warning("Dog walks: couldn't update %s (%s: %s)", target, type(err).__name__, err)
            self.status = "not updated"
