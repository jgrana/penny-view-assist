"""Let go2rtc relay Nest cameras to the Penny wall screen.

The wall's browser (Luakit / WebKitGTK) has no WebRTC, and new Nest cameras only
stream over WebRTC, so the wall can't play them directly. The go2rtc app can: its
`hass://supervisor?entity_id=camera.x` source makes a Nest-shaped WebRTC offer and
plays the stream as MSE video, which the wall can show.

go2rtc still asks Home Assistant for the answer with the old one-shot websocket
command `camera/web_rtc_offer`, which Home Assistant dropped in favour of the
streaming `camera/webrtc/offer`. This module puts the old command back on top of the
current camera API: it passes the offer to the camera and replies with the answer.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.camera.helper import get_camera_from_entity_id
from homeassistant.components.camera.webrtc import (
    WebRTCAnswer,
    WebRTCError,
    WebRTCMessage,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util.ulid import ulid_now

_LOGGER = logging.getLogger(__name__)

ANSWER_TIMEOUT = 20  # seconds to wait for the camera's answer
SESSION_LIFETIME = 15 * 60  # close the camera session after this long


@websocket_api.websocket_command(
    {
        vol.Required("type"): "camera/web_rtc_offer",
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("offer"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_legacy_webrtc_offer(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Answer a WebRTC offer in one reply (the pre-2025 camera API)."""
    try:
        camera = get_camera_from_entity_id(hass, msg["entity_id"])
    except HomeAssistantError as ex:
        connection.send_error(msg["id"], "home_assistant_error", str(ex))
        return

    session_id = ulid_now()
    answer: asyncio.Future[str] = hass.loop.create_future()

    @callback
    def send_message(message: WebRTCMessage) -> None:
        if answer.done():
            return
        if isinstance(message, WebRTCAnswer):
            answer.set_result(message.answer)
        elif isinstance(message, WebRTCError):
            answer.set_exception(HomeAssistantError(f"{message.code}: {message.message}"))

    try:
        await camera.async_handle_async_webrtc_offer(msg["offer"], session_id, send_message)
        sdp = await asyncio.wait_for(answer, ANSWER_TIMEOUT)
    except (HomeAssistantError, TimeoutError) as ex:
        _LOGGER.warning("Penny camera relay: no answer from %s: %s", msg["entity_id"], ex)
        camera.close_webrtc_session(session_id)
        connection.send_error(msg["id"], "web_rtc_offer_failed", str(ex) or "timeout")
        return

    hass.loop.call_later(SESSION_LIFETIME, camera.close_webrtc_session, session_id)
    connection.send_result(msg["id"], {"answer": sdp})


@callback
def async_setup(hass: HomeAssistant) -> None:
    """Register the legacy offer command unless Home Assistant still has it."""
    handlers = hass.data.get(websocket_api.DOMAIN, {})
    if "camera/web_rtc_offer" in handlers:
        return
    websocket_api.async_register_command(hass, ws_legacy_webrtc_offer)
    _LOGGER.info("Penny camera relay: camera/web_rtc_offer is available for go2rtc")
