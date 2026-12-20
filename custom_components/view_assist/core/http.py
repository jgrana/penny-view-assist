"""Handles HTTP functions."""

from __future__ import annotations

import logging
from pathlib import Path
import shutil

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from ..const import DOMAIN, URL_BASE, VA_SUB_DIRS  # noqa: TID252
from ..typed import VAConfigEntry  # noqa: TID252

_LOGGER = logging.getLogger(__name__)


class HTTPManager:
    """Manage HTTP paths."""

    def __init__(self, hass: HomeAssistant, config: VAConfigEntry) -> None:
        """Initialise."""
        self.hass = hass
        self.config = config

    async def async_setup(self) -> bool:
        """Set up the HTTP Manager."""
        await self.create_url_paths()
        return True

    async def async_unload(self) -> bool:
        """Unload the HTTP Manager."""
        # Currently nothing to unload
        return True

    async def _async_register_path(self, url: str, path: str):
        """Register resource path if not already registered."""
        try:
            await self.hass.http.async_register_static_paths(
                [StaticPathConfig(url, path, False)]
            )
            _LOGGER.debug("Registered resource path from %s", path)
        except RuntimeError:
            # Runtime error - likley this is already registered.
            _LOGGER.debug("Resource path already registered")

    async def create_url_paths(self):
        """Create viewassist url paths."""

        # Create config/view_assist path if it doesn't exist
        va_dir = self.hass.config.path(DOMAIN)
        Path(va_dir).mkdir(exist_ok=True)

        # Create out list of standard sub dirs
        for sub_dir in VA_SUB_DIRS:
            Path(va_dir, sub_dir).mkdir(exist_ok=True)

        await self._async_register_path(f"/{URL_BASE}", va_dir)

        # Penny: install our custom overlays (corner pill) shipped with this fork
        await self.hass.async_add_executor_job(self._sync_penny_overlays, va_dir)
        # Penny: install the "Hey Penny" wake word for the Assist Satellite app
        await self.hass.async_add_executor_job(self._sync_penny_wakewords)
        # Penny: install sounds (nursery white noise) into /media/penny
        await self.hass.async_add_executor_job(self._sync_penny_sounds)

    @staticmethod
    def _sync_penny_wakewords() -> None:
        """Copy penny/wakewords/* into the Assist Satellite app's custom wake word folder."""
        src = Path(__file__).parent.parent / "penny" / "wakewords"
        app_dir = Path("/share/assist_satellite")
        if not src.is_dir() or not app_dir.is_dir():
            return
        dst = app_dir / "wakewords" / "custom" / "microwakeword"
        dst.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.suffix in (".tflite", ".json"):
                target = dst / f.name
                if not target.exists() or target.read_bytes() != f.read_bytes():
                    shutil.copyfile(f, target)
                    _LOGGER.info("Penny: installed wake word file %s", target)

    @staticmethod
    def _sync_penny_sounds() -> None:
        """Copy penny/sounds/* into /media/penny so Media Sources and speakers can play them."""
        src = Path(__file__).parent.parent / "penny" / "sounds"
        media = Path("/media")
        if not src.is_dir() or not media.is_dir():
            return
        dst = media / "penny"
        dst.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.suffix in (".mp3", ".flac", ".wav"):
                target = dst / f.name
                if not target.exists() or target.stat().st_size != f.stat().st_size:
                    shutil.copyfile(f, target)
                    _LOGGER.info("Penny: installed sound %s", target)

    @staticmethod
    def _sync_penny_overlays(va_dir: str) -> None:
        """Copy penny/custom_overlays/* into config/view_assist/custom_overlays/."""
        src = Path(__file__).parent.parent / "penny" / "custom_overlays"
        if not src.is_dir():
            return
        dst = Path(va_dir, "custom_overlays")
        dst.mkdir(exist_ok=True)
        for f in src.iterdir():
            if f.is_file():
                target = dst / f.name
                if not target.exists() or target.read_bytes() != f.read_bytes():
                    shutil.copyfile(f, target)
                    _LOGGER.info("Penny: installed overlay file %s", target)
