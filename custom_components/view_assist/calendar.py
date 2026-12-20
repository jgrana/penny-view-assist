"""Penny "busy" calendars.

Each busy calendar mirrors one or more other calendars and replaces every title
with "Busy", so work meetings can show on the family wall without details.
Configured in config/view_assist/penny_busy.yaml (created with defaults on first
start). Only the View Assist master entry sets these up.
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Any

import yaml

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.const import CONF_TYPE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util, slugify

from .typed import VAConfigEntry, VAType

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = dt.timedelta(minutes=5)
CONFIG_FILE = "view_assist/penny_busy.yaml"
DEFAULT_CONFIG = """\
# Penny "busy" calendars (penny-view-assist).
# Each one mirrors the source calendars with every title replaced, so the wall
# shows that someone is busy without showing what the meeting is.
# After editing, reload View Assist (Settings > Devices & services) or restart.
busy_calendars:
  - name: John busy
    sources:
      - calendar.john_gofractional_com
      - calendar.john_useharvest_com
    title: Busy
    include_all_day: false
"""


def _load_config(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [c for c in data.get("busy_calendars", []) if c.get("name") and c.get("sources")]


async def async_setup_entry(
    hass: HomeAssistant, entry: VAConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up busy calendars for the master entry."""
    if entry.data.get(CONF_TYPE) != VAType.MASTER_CONFIG:
        return
    configs = await hass.async_add_executor_job(_load_config, Path(hass.config.path(CONFIG_FILE)))
    async_add_entities([PennyBusyCalendar(hass, c) for c in configs], update_before_add=True)


def _parse(value: str) -> dt.datetime | dt.date:
    if "T" in value or " " in value:
        parsed = dt_util.parse_datetime(value)
        if parsed is None:
            raise ValueError(value)
        return dt_util.as_local(parsed)
    return dt.date.fromisoformat(value)


class PennyBusyCalendar(CalendarEntity):
    """A calendar that shows other calendars' events as 'Busy'."""

    _attr_has_entity_name = False
    _attr_icon = "mdi:briefcase-clock"

    def __init__(self, hass: HomeAssistant, conf: dict[str, Any]) -> None:
        self.hass = hass
        self._sources: list[str] = list(conf["sources"])
        self._title: str = conf.get("title") or "Busy"
        self._all_day: bool = bool(conf.get("include_all_day", False))
        self._attr_name = conf["name"]
        self._attr_unique_id = f"penny_busy_{slugify(conf['name'])}"
        self._event: CalendarEvent | None = None

    @property
    def event(self) -> CalendarEvent | None:
        return self._event

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"sources": self._sources}

    async def async_update(self) -> None:
        now = dt_util.now()
        events = await self.async_get_events(self.hass, now - dt.timedelta(hours=12), now + dt.timedelta(days=7))
        current = [e for e in events if not e.all_day and e.end_datetime_local > now]
        self._event = current[0] if current else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: dt.datetime, end_date: dt.datetime
    ) -> list[CalendarEvent]:
        sources = [s for s in self._sources if hass.states.get(s)]
        if not sources:
            return []
        try:
            resp = await hass.services.async_call(
                "calendar",
                "get_events",
                {"entity_id": sources, "start_date_time": start_date, "end_date_time": end_date},
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Penny busy calendar %s: %s", self.name, err)
            return []

        timed: list[tuple[dt.datetime, dt.datetime]] = []
        all_day: set[tuple[dt.date, dt.date]] = set()
        for data in (resp or {}).values():
            for ev in data.get("events", []):
                try:
                    start, end = _parse(ev["start"]), _parse(ev["end"])
                except (KeyError, ValueError):
                    continue
                if isinstance(start, dt.datetime):
                    timed.append((start, end))
                elif self._all_day:
                    all_day.add((start, end))

        # Merge overlapping or back-to-back meetings into one busy block
        merged: list[list[dt.datetime]] = []
        for start, end in sorted(timed):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])

        out = [CalendarEvent(start=s, end=e, summary=self._title) for s, e in merged]
        out += [CalendarEvent(start=s, end=e, summary=self._title) for s, e in sorted(all_day)]
        return sorted(out, key=lambda e: (e.start_datetime_local, e.all_day))
