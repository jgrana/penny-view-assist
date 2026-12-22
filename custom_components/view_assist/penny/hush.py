"""Penny: stop talking.

Service `view_assist.penny_hush` cuts Penny off in any phase: a reply, an announcement, or while she listens or
thinks. The wall calls it when someone taps her or her speech bubble. (Saying "Stop" while she talks does the same,
without this: the satellite app listens for that word itself.) Ringing timers keep ringing.

The satellite app (OHF Linux Voice Assistant) takes the command on its local control channel, which only answers on
the Pi itself. Its media player's stop only stops music, not a reply.
"""

from __future__ import annotations

import logging

import aiohttp
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)
CONTROL_URL = "ws://127.0.0.1:6055/v2"


async def async_hush(hass: HomeAssistant) -> None:
    try:
        async with async_get_clientsession(hass).ws_connect(
            CONTROL_URL, timeout=aiohttp.ClientWSTimeout(ws_close=1), heartbeat=None
        ) as ws:
            await ws.receive(timeout=3)  # its hello: commands sent before it may be lost
            await ws.send_json({"command": "listening_stop"})
    except (aiohttp.ClientError, TimeoutError, OSError) as err:
        raise HomeAssistantError(f"Penny's voice app didn't take the stop: {err}") from err


def async_setup(hass: HomeAssistant) -> None:
    async def handle(_: ServiceCall) -> None:
        await async_hush(hass)

    hass.services.async_register(DOMAIN, "penny_hush", handle, schema=vol.Schema({}))
