"""Register the Penny wall page as the Home Assistant panel /penny.

The page itself is js_modules/penny_wall.js (served by View Assist at
/view_assist/js/). The wall kiosk shows it full screen; Beacon stays at its own
panel for meals, chores and its other pages.
"""

from __future__ import annotations

import logging

from homeassistant.components import frontend, panel_custom
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

URL_PATH = "penny"
WALL_VERSION = "0.1.1"  # keep in step with PENNY_WALL_VERSION in penny_wall.js


async def async_setup(hass: HomeAssistant) -> None:
    """Add the Penny panel to the sidebar (once)."""
    if URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        return
    try:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=URL_PATH,
            webcomponent_name="penny-wall",
            module_url=f"/view_assist/js/penny_wall.js?v={WALL_VERSION}",
            sidebar_title="Penny",
            sidebar_icon="mdi:view-dashboard-variant",
            require_admin=False,
            config={},
        )
    except ValueError as err:  # already registered after a reload
        _LOGGER.debug("Penny wall panel: %s", err)
