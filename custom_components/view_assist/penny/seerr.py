"""Penny: ask for movies and series that aren't on Plex yet, through Home Assistant's Seerr integration.

Home Assistant's own integration (domain `overseerr`, shown as Seerr) holds the address and the key and talks to the server.
This makes its answers small enough for the wall and for Claude, and says in plain words what became of a request.

Service `view_assist.penny_seerr` (returns a response):
    find    query                -> items: id, kind (movie | series), title, year, about, poster, status, can_request
    request id, kind, seasons    -> say. seasons only for a series: "all", "first" or numbers like "1,2"
    list                         -> requests, newest first: title, kind, year, poster, status, asked, by
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_seerr"
SEERR = "overseerr"
DATA = f"{DOMAIN}_penny_seerr"
KEEP_S = 60  # Seerr looks up every title of the list one by one
KINDS = {"movie": "movie", "series": "tv"}
POSTER = "https://image.tmdb.org/t/p/w342"
POSTER_PATH = re.compile(r"^/[\w-]+\.(jpg|png|webp)$")

# Seerr's own numbers for how far a title is
WAITING, COMING, PARTLY, HERE, BLOCKED = 2, 3, 4, 5, 6
WORDS = {WAITING: "Waiting for approval", COMING: "On its way", PARTLY: "Partly on Plex", HERE: "On Plex", BLOCKED: "Blocked in Seerr"}
DECLINED = 3  # of a request, not of a title


def _status(info: dict[str, Any] | None) -> int:
    try:
        return int((info or {}).get("status") or 0)
    except (TypeError, ValueError):
        return 0


def compact(media: dict[str, Any], kind: str | None = None) -> dict[str, Any] | None:
    """One title. None for people, which a search finds too."""
    raw = str(kind or media.get("media_type") or "")
    kind = {"movie": "movie", "tv": "series"}.get(raw)
    title = media.get("title") or media.get("name")
    if kind is None or not title:
        return None
    day = media.get("release_date") or media.get("first_air_date")
    path = media.get("poster_path") or ""
    status = _status(media.get("media_info"))
    return {
        "id": media["id"],
        "kind": kind,
        "title": title,
        "year": int(str(day)[:4]) if day else None,
        "about": (media.get("overview") or "")[:600],
        "poster": POSTER + path if POSTER_PATH.match(path) else None,
        "status": WORDS.get(status, ""),
        # More seasons of a series that is partly there can be asked for
        "can_request": status not in (WAITING, COMING, HERE, BLOCKED),
    }


def seasons_of(text: str) -> str | list[int] | None:
    """What Seerr wants for "all", "first" or "1, 2". None when it is none of these."""
    text = text.strip().lower()
    if text in ("first", "the first", "season 1"):
        return [1]
    if text in ("all", "everything", "all seasons"):
        return "all"
    found = [int(n) for n in re.findall(r"\d+", text)]
    return sorted(set(found)) if found and all(0 < n < 100 for n in found) and len(found) <= 40 else None


class SeerrError(Exception):
    """Something to tell the family."""


class Seerr:
    """The three things the family can do."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Nothing is read until somebody looks."""
        self.hass = hass
        self.kept: tuple[float, list[dict[str, Any]]] | None = None

    def _entry(self) -> str:
        loaded = self.hass.config_entries.async_loaded_entries(SEERR)
        if loaded:
            return loaded[0].entry_id
        if self.hass.config_entries.async_entries(SEERR):
            raise SeerrError("Seerr isn't answering right now.")
        raise SeerrError("Seerr isn't connected to Home Assistant yet.")

    async def _ask(self, service: str, **data: Any) -> dict[str, Any]:
        data["config_entry_id"] = self._entry()
        try:
            return await self.hass.services.async_call(SEERR, service, data, blocking=True, return_response=True) or {}
        except ServiceValidationError as err:
            if err.translation_key == "nothing_to_request":
                raise SeerrError("There is nothing new to request: it has been asked for already, or it is on Plex.") from err
            raise SeerrError("Seerr didn't accept that.") from err
        except (HomeAssistantError, TimeoutError) as err:
            _LOGGER.warning("Penny Seerr: %s", type(err).__name__)  # the message can hold the address
            raise SeerrError("Seerr didn't answer.") from err

    async def find(self, query: str) -> list[dict[str, Any]]:
        """Titles that match, the likeliest first (Seerr's order)."""
        if len(query.strip()) < 2:
            return []
        found = await self._ask("search_media", query=query.strip()[:100])
        return [m for r in found.get("results", []) if (m := compact(r))][:20]

    async def request(self, media_id: int, kind: str, seasons: str) -> str:
        """Ask for it. Returns what to say."""
        extra: dict[str, Any] = {}
        if kind == "series":
            wanted = seasons_of(seasons)
            if wanted is None:
                raise SeerrError("Which seasons? All of them, only the first, or numbers like 1 and 2.")
            extra["seasons"] = wanted
        answer = await self._ask("request_media", media_type=KINDS[kind], media_id=media_id, **extra)
        self.kept = None
        if int((answer.get("request") or {}).get("status") or 0) == 1:
            return "Asked for it. It still has to be approved in Seerr."
        return "Asked for it. It shows up on Plex once it has been found and downloaded."

    async def requests(self) -> list[dict[str, Any]]:
        """What the family asked for, newest first."""
        if self.kept and time.monotonic() - self.kept[0] < KEEP_S:
            return self.kept[1]
        out = []
        for r in (await self._ask("get_requests", sort_order="added")).get("requests", []):
            # A title Seerr couldn't look up comes without its details
            if not (media := r.get("media") or {}) or not (item := compact(media, "movie" if "title" in media else "tv")):
                continue
            declined = int(r.get("status") or 0) == DECLINED
            who = r.get("requested_by") or {}
            out.append({k: item[k] for k in ("id", "kind", "title", "year", "about", "poster")} | {
                "status": "Declined" if declined else item["status"] or "Asked for",
                "asked": str(r.get("created_at") or "")[:10],
                "by": who.get("display_name") or who.get("username") or who.get("plex_username") or "",
            })
        self.kept = (time.monotonic(), out)
        return out


async def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Set up the service."""
    seerr = Seerr(hass)
    hass.data[DATA] = seerr

    async def handle(call: ServiceCall) -> dict[str, Any]:
        d = call.data
        try:
            match d["action"]:
                case "find":
                    return {"items": await seerr.find(d["query"])}
                case "request":
                    if not d["id"]:
                        raise SeerrError("Find the title first.")
                    return {"requested": True, "say": await seerr.request(d["id"], d["kind"], d["seasons"])}
                case _:
                    return {"requests": await seerr.requests()}
        except SeerrError as err:
            return {"error": str(err), "say": str(err)}

    hass.services.async_register(DOMAIN, SERVICE, handle, schema=vol.Schema({
        vol.Required("action"): vol.In(("find", "request", "list")),
        vol.Optional("query", default=""): cv.string,
        vol.Optional("id", default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional("kind", default="movie"): vol.In(tuple(KINDS)),
        vol.Optional("seasons", default=""): vol.All(vol.Coerce(str), cv.string),
    }), supports_response=SupportsResponse.ONLY)

    @callback
    def cleanup() -> None:
        hass.data.pop(DATA, None)
        hass.services.async_remove(DOMAIN, SERVICE)

    entry.async_on_unload(cleanup)
