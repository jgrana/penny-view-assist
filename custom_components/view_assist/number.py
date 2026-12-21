"""Penny wall screen backlight.

A "Wall brightness" slider (number.wall_brightness) for the wall monitor's backlight.
It goes through the Penny Kiosk app's REST server on this machine
(GET /brightness, POST /set_brightness), which sets the monitor over HDMI with
ddcutil (DDC/CI). Needs Penny Kiosk 1.3.2-penny.5, DDC/CI turned on in the monitor's
own menu, and the i2c-dev kernel module loaded on the host. Until then the entity
shows as unavailable. Only the View Assist master entry sets it up.
"""

from __future__ import annotations

import datetime as dt
import logging

import aiohttp

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import CONF_TYPE, PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .typed import VAConfigEntry, VAType

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = dt.timedelta(minutes=5)
KIOSK_URL = "http://127.0.0.1:8080"  # Penny Kiosk REST server (host network, localhost only)
TIMEOUT = aiohttp.ClientTimeout(total=20)


async def async_setup_entry(
    hass: HomeAssistant, entry: VAConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the wall brightness slider for the master entry."""
    if entry.data.get(CONF_TYPE) != VAType.MASTER_CONFIG:
        return
    async_add_entities([PennyWallBrightness(hass)], update_before_add=True)


class PennyWallBrightness(NumberEntity):
    """The wall monitor's backlight, 0 to 100."""

    _attr_has_entity_name = False
    _attr_name = "Wall brightness"
    _attr_unique_id = "penny_wall_brightness"
    _attr_icon = "mdi:brightness-6"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._attr_available = False
        self._logged_unavailable = False

    async def _call(self, method: str, path: str, payload: dict | None = None) -> dict:
        session = async_get_clientsession(self.hass)
        async with session.request(method, KIOSK_URL + path, json=payload, timeout=TIMEOUT) as resp:
            data = await resp.json(content_type=None)
        # The REST server wraps handler results as {"success": .., "result": {...}}
        inner = data.get("result") if isinstance(data.get("result"), dict) else data
        if not (data.get("success") and inner.get("success", True)):
            raise RuntimeError(inner.get("error") or data.get("error") or "kiosk error")
        return inner

    async def async_update(self) -> None:
        """Read the backlight from the monitor."""
        try:
            data = await self._call("GET", "/brightness")
            value = int(data["brightness"])
            maximum = int(data.get("max") or 100)
        except (aiohttp.ClientError, TimeoutError, RuntimeError, KeyError, ValueError) as err:
            if not self._logged_unavailable:
                _LOGGER.info("Wall brightness unavailable: %s", err)
                self._logged_unavailable = True
            self._attr_available = False
            return
        self._logged_unavailable = False
        self._attr_available = True
        self._attr_native_value = round(value * 100 / maximum) if maximum else value

    async def async_set_native_value(self, value: float) -> None:
        """Set the backlight."""
        await self._call("POST", "/set_brightness", {"value": int(round(value))})
        self._attr_native_value = int(round(value))
        self._attr_available = True
        self.async_write_ha_state()
