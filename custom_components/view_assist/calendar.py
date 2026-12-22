"""Penny "busy" calendars.

Each busy calendar mirrors one or more other calendars and replaces every title
with "Busy", so work meetings can show on the family wall without details.
Configured in config/view_assist/penny_busy.yaml (created with defaults on first
start). Only the View Assist master entry sets these up.

Also "Dog walks": the dog walker's schedule from Sniffr (penny/walks.py), read-only.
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
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util, slugify

from .penny import walks as penny_walks, walks_copy as penny_walks_copy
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
    async_add_entities([PennyWalksCalendar(hass)])


class PennyWalksCalendar(CalendarEntity):
    """The dog's walks from Sniffr. Off (no events) until someone has typed in their sign-in."""

    _attr_has_entity_name = False
    _attr_icon = "mdi:dog-side"
    _attr_name = "Dog walks"
    _attr_unique_id = "penny_dog_walks"
    REFRESH = dt.timedelta(minutes=20)
    KEEP = dt.timedelta(hours=24)  # old answers are better than none, for a day

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._path = Path(hass.config.path(penny_walks.CONFIG_FILE))
        self._config: dict[str, str] | None = None
        self._client: penny_walks.Sniffr | None = None
        self._walks: list[penny_walks.Walk] = []
        self._status = "not set up"
        self._asked: dt.datetime | None = None
        self._read: dt.datetime | None = None
        self._copier = penny_walks_copy.Copier(hass)
        self._copied: str | None = None

    async def async_added_to_hass(self) -> None:
        # In the background: a slow or missing Sniffr must not hold up Home Assistant's start.
        self.async_schedule_update_ha_state(force_refresh=True)

    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        return next((e for e in self._events() if e.end_datetime_local > now), None)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"status": self._status, "last_read": self._read.isoformat() if self._read else None, "copy": self._copier.status}

    async def async_update(self) -> None:
        read = self._read
        await self._async_read()
        target = await self.hass.async_add_executor_job(
            penny_walks_copy.load_target, Path(self.hass.config.path(penny_walks_copy.CONFIG_FILE)))
        # After every good read, when the target changes, and each minute while it couldn't be updated.
        if self._status == "ok" and (self._read != read or target != self._copied or self._copier.status not in ("ok", "off")):
            await self._copier.sync(target, self._events(), dt_util.now(), penny_walks.DAYS_AHEAD)
            self._copied = target

    async def _async_read(self) -> None:
        now = dt_util.now()
        config = await self.hass.async_add_executor_job(penny_walks.load_config, self._path)
        if config != self._config:
            self._config, self._client, self._asked = config, None, None
            if config["email"] and config["password"]:
                # Its own session: no cookies shared with the rest of Home Assistant.
                self._client = penny_walks.Sniffr(async_create_clientsession(self.hass), config["email"], config["password"], config["dog"])
            else:
                self._walks, self._status = [], "file has a typo" if config.get("broken") else "not set up"
        if not self._client or (self._asked and now - self._asked < self.REFRESH):
            return
        self._asked = now
        try:
            self._walks = await self._client.walks(now.date())
            self._status, self._read = "ok", now
        except penny_walks.SniffrRefused:
            _LOGGER.warning("Dog walks: Sniffr refused the email or password in %s", penny_walks.CONFIG_FILE)
            self._client, self._walks, self._status = None, [], "sign-in refused"
        except penny_walks.SniffrError as err:
            _LOGGER.warning("Dog walks: Sniffr couldn't be read (%s)", err.args[0])
            self._status = "not answering"
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            _LOGGER.warning("Dog walks: Sniffr's answer has changed (%r)", err)
            self._status = "answer not understood"
        if self._status != "ok" and self._read and now - self._read > self.KEEP:
            self._walks = []

    def _events(self) -> list[CalendarEvent]:
        name = self._client.dog_name if self._client else "Dog"
        zone = dt_util.get_default_time_zone()
        out = []
        for w in self._walks:
            start, end = (dt.datetime.combine(w.date, t, zone) for t in (w.start, w.end))
            if end <= start:
                end = start + dt.timedelta(minutes=w.minutes or 30)
            facts = [f"{w.minutes} minute walk" if w.minutes else None, "Every week" if w.weekly else "One time",
                     {"unconfirmed": "Still needs confirming in Sniffr", "done": "Done"}.get(w.state)]
            out.append(CalendarEvent(
                start=start, end=end, uid=w.uid, description=". ".join(f for f in facts if f),
                summary=f"{name}’s walk" + (f" · {w.walker.split()[0]}" if w.walker else "") + (" (to confirm)" if w.state == "unconfirmed" else "")))
        return sorted(out, key=lambda e: e.start_datetime_local)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: dt.datetime, end_date: dt.datetime
    ) -> list[CalendarEvent]:
        return [e for e in self._events() if e.start_datetime_local < end_date and e.end_datetime_local > start_date]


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
