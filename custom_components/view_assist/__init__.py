"""View Assist custom integration."""

import logging

from homeassistant import config_entries
from homeassistant.const import CONF_TYPE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import discovery_flow

from .const import DOMAIN
from .core import CoreManager
from .data import set_runtime_data_for_config
from .devices import DeviceManager
from .helpers import get_integration_entries, get_master_config_entry, is_first_instance
from .penny import answers as penny_answers
from .penny import assistant as penny_assistant
from .penny import changes as penny_changes
from .penny import deploy as penny_deploy
from .penny import conversation_log as penny_conversation_log
from .penny import calendar_edit as penny_calendar_edit
from .penny import hush as penny_hush
from .penny import memory as penny_memory
from .penny import pantry as penny_pantry
from .penny import recipes as penny_recipes
from .penny import own_timers as penny_own_timers
from .penny import plex as penny_plex
from .penny import seerr as penny_seerr
from .penny import research as penny_research
from .penny import selftest as penny_selftest
from .penny import todo_due as penny_todo_due
from .penny import camera_relay as penny_camera_relay
from .penny import voice as penny_voice
from .penny import wall_panel as penny_wall_panel
from .migration import async_migrate_view_assist_config_entry
from .typed import VAConfigEntry, VAType

_LOGGER = logging.getLogger(__name__)


def migrate_to_section(entry: VAConfigEntry, params: list[str]):
    """Build a section for the config entry."""
    section = {}
    for param in params:
        if entry.options.get(param):
            section[param] = entry.options.pop(param)
    return section


async def async_migrate_entry(
    hass: HomeAssistant,
    entry: VAConfigEntry,
) -> bool:
    """Migrate config entry if needed."""
    return await async_migrate_view_assist_config_entry(hass, entry)


async def async_setup_entry(hass: HomeAssistant, entry: VAConfigEntry):
    """Set up View Assist from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    has_master_entry = get_master_config_entry(hass)
    is_master_entry = has_master_entry and entry.data[CONF_TYPE] == VAType.MASTER_CONFIG

    if not has_master_entry:
        # Start a config flow to add a master entry if no master entry
        if is_first_instance(hass, entry):
            _LOGGER.debug("No master entry found, starting config flow")
            discovery_flow.async_create_flow(
                hass,
                DOMAIN,
                {"source": config_entries.SOURCE_INTEGRATION_DISCOVERY},
                {"name": VAType.MASTER_CONFIG},
            )
            return True
        return False

    # Set runtime data
    set_runtime_data_for_config(hass, entry, is_master_entry)

    if is_master_entry:
        # Load asset manager
        await CoreManager(hass, entry).async_start()
        # Penny: show Claude's spoken answers on the wall screen
        penny_answers.async_setup(hass, entry)
        # Penny: log every conversation for the weekly review (/config/penny/conversations)
        penny_conversation_log.async_setup(hass, entry)
        # Penny: what she remembers about the family (sensor.penny_memory, view_assist.penny_memory)
        await penny_memory.async_setup(hass, entry)
        # Penny: staples in Grocy for voice, the wall and Claude (sensor.penny_pantry)
        penny_pantry.async_setup(hass, entry)
        # Penny: the recipe book, notes, pantry-aware shopping, dinner ideas (view_assist.penny_recipes)
        penny_recipes.async_setup(hass, entry)
        # Penny: spoken change requests become pull requests (view_assist.penny_change)
        await penny_changes.async_setup(hass, entry)
        # Penny: what is merged on GitHub installs itself; merging from the wall (sensor.penny_deploy)
        await penny_deploy.async_setup(hass, entry)
        # Penny: web answers and research through Firecrawl (sensor.penny_research)
        await penny_research.async_setup(hass, entry)
        # Penny: who is speaking (sensor.penny_speaker, view_assist.penny_voice)
        await penny_voice.async_setup(hass, entry)
        # Penny: pass a request on to the owner's own Claude assistant (view_assist.penny_assistant)
        await penny_assistant.async_setup(hass, entry)
        # Penny: let go2rtc relay Nest cameras to the wall (old camera/web_rtc_offer command)
        penny_camera_relay.async_setup(hass)
        # Penny: move, change and delete calendar events (view_assist.penny_calendar)
        penny_calendar_edit.async_setup(hass, entry)
        # Penny: Home Assistant's own timer commands use her timers
        penny_own_timers.async_setup(hass, entry)
        # Penny: to-dos get a due date by voice (view_assist.penny_todo)
        penny_todo_due.async_setup(hass, entry)
        # Penny: the Plex library on the wall, played on the TV (sensor.penny_plex, view_assist.penny_plex)
        await penny_plex.async_setup(hass, entry)
        # Penny: movies and series that aren't on Plex yet, asked for in Seerr (view_assist.penny_seerr)
        await penny_seerr.async_setup(hass, entry)
        # Penny: stop talking (view_assist.penny_hush)
        penny_hush.async_setup(hass)
        # Penny: test herself (sensor.penny_selftest, view_assist.penny_selftest)
        await penny_selftest.async_setup(hass, entry)
        # Penny: the wall's home page, panel /penny
        await penny_wall_panel.async_setup(hass)
    else:
        # Load device manager
        await DeviceManager(hass, entry).async_setup()

    # Add config change listener
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def _async_update_listener(hass: HomeAssistant, config_entry: VAConfigEntry):
    """Handle config options update."""
    # Reload the integration when the options change.
    hass.config_entries.async_schedule_reload(config_entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: VAConfigEntry):
    """Unload a config entry."""

    # Unload js resources
    if entry.data[CONF_TYPE] == VAType.MASTER_CONFIG:
        return await CoreManager.async_unload(hass, entry)
    return await DeviceManager.async_unload(hass, entry)
