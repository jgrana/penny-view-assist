"""Penny: the family's Plex library on the wall, and playing it on the living room TV.

Uses the connection of Home Assistant's own Plex integration (no address or key of ours). Lists are read as Plex sends them
(XML), because its Python library asks the server again for every missing field.

- Service `view_assist.penny_plex` (returns a response), action:
    home      -> continue watching, new films, new series, favorites, how much there is
    list      -> library: movies | shows; sort: title | added | year | score; genre; unseen; search
    search    -> query: films and series in the library
    item      -> id: summary, cast, genres; for a series its seasons and episodes, and which one is next
    favorite  -> id, on: the family's bookmarks (kept here, not in Plex)
    play      -> id or title, from_start: turns the TV on and plays it there. Answers at once; the sensor tells the rest
    control   -> do: pause | resume | stop | back | forward
- `sensor.penny_plex`: idle, waking, starting, playing, paused, failed; attributes title, id, message, position, duration, favorites.
- The TV gets the video itself (DLNA, Home Assistant's `dlna_dmr`), not through its Plex app: that one takes no commands. It only
  plays plain http, so the Pi fetches the file from the Plex server and passes it on, and tells Plex how far it is.
- Pictures: /api/penny/plex_image/<id>/<poster|still|art>, small ones made by the Plex server, with signed addresses.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import socket
import time
from collections import OrderedDict
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode, urljoin
from xml.etree.ElementTree import Element

import aiohttp
import voluptuous as vol
from aiohttp import web

from homeassistant.components import network
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from . import plex_logic as logic

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_plex"
SENSOR = "sensor.penny_plex"
DATA = f"{DOMAIN}_penny_plex"
TV = "media_player.living_room_tv"
TV_REMOTE = "remote.living_room_tv"
TV_NAME = "living room TV"
SORTS = ("title", "added", "year", "score")
SIZES = {"poster": (240, 360), "still": (400, 225), "art": (1080, 608)}
KEEP_S = 300
AHEAD = 16 * 1024 * 1024  # the TV may fill its memory first
SIGNED = timedelta(days=2)
IMAGES = 260


class PlexError(Exception):
    """Something to tell the family."""


class Plex:
    """The library, the bookmarks and the TV."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Nothing is read until somebody looks."""
        self.hass = hass
        self.store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.penny_plex")
        self.favorites: dict[str, dict[str, Any]] = {}
        self.pics: dict[str, dict[str, str]] = {}
        self.signed: dict[str, tuple[float, str]] = {}
        self.images: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self.kept: dict[str, tuple[float, Any]] = {}
        self.state: dict[str, Any] = {"state": "idle"}
        self.playing: asyncio.Task | None = None
        self.streams: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.now: dict[str, Any] = {}
        self.at = 0
        self.transport = ""
        self.jump = self.jumps = 0

    # ------------------------------------------------------------------ Plex

    def server(self) -> Any:
        """The connected server (a plexapi PlexServer)."""
        return self._link().plex_server

    def _link(self) -> Any:
        """What Home Assistant's Plex integration holds: the server and the account."""
        try:
            from homeassistant.components.plex.helpers import get_plex_servers  # noqa: PLC0415

            return next(iter(get_plex_servers(self.hass).values()))
        except (ImportError, StopIteration, AttributeError, KeyError) as err:
            raise PlexError("Plex isn't connected right now.") from err

    async def _run(self, fn: Any, *args: Any) -> Any:
        try:
            return await self.hass.async_add_executor_job(fn, *args)
        except PlexError:
            raise
        except Exception as err:
            _LOGGER.warning("Penny Plex: %s", type(err).__name__)  # the message can hold the address with its key
            raise PlexError("The Plex server didn't answer.") from err

    def _get(self, path: str, params: dict[str, Any] | None = None, size: int | None = None) -> Element:
        headers = {"X-Plex-Container-Start": "0", "X-Plex-Container-Size": str(size)} if size else None
        found = self.server().query(path, params=params, headers=headers, timeout=20)
        return found if found is not None else Element("MediaContainer")

    def _items(self, root: Element) -> list[dict[str, Any]]:
        out = []
        for el in root.iter():
            if el.tag not in ("Video", "Directory") or (item := logic.compact(el)) is None:
                continue
            self.pics[item["id"]] = logic.pictures(el)
            out.append(item)
        return out

    async def _kept(self, key: str, fn: Any, *args: Any) -> Any:
        """Read once every few minutes: the library changes a few times a day."""
        if (hit := self.kept.get(key)) and time.monotonic() - hit[0] < KEEP_S:
            return hit[1]
        value = await self._run(fn, *args)
        self.kept[key] = (time.monotonic(), value)
        return value

    def _sections(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {"movies": [], "shows": []}
        for d in self._get("/library/sections").findall("Directory"):
            if d.attrib.get("type") in ("movie", "show"):
                out["movies" if d.attrib["type"] == "movie" else "shows"].append(d.attrib["key"])
        return out

    def _library(self, keys: list[str], kind: str) -> list[dict[str, Any]]:
        out = []
        for key in keys:
            out += self._items(self._get(f"/library/sections/{key}/all", {"type": 1 if kind == "movies" else 2, "sort": "titleSort"}, 5000))
        return out

    def _genres(self, keys: list[str]) -> list[dict[str, str]]:
        found: dict[str, str] = {}
        for key in keys:
            for d in self._get(f"/library/sections/{key}/genre").findall("Directory"):
                found.setdefault(d.attrib.get("title", ""), "")
        return [{"name": n} for n in sorted(found) if n]

    async def library(self, kind: str) -> list[dict[str, Any]]:
        """Every film, or every series, by title."""
        keys = (await self._kept("sections", self._sections))[kind]
        return await self._kept(f"all-{kind}", self._library, keys, kind)

    def _by_genre(self, keys: list[str], kind: str, genre: str) -> list[dict[str, Any]]:
        out = []
        for key in keys:
            ids = [d.attrib["key"] for d in self._get(f"/library/sections/{key}/genre").findall("Directory") if d.attrib.get("title") == genre]
            if ids:
                out += self._items(self._get(f"/library/sections/{key}/all", {"type": 1 if kind == "movies" else 2, "genre": ids[0], "sort": "titleSort"}, 5000))
        return out

    def _continue(self) -> list[dict[str, Any]]:
        try:
            found = self._items(self._get("/hubs/continueWatching/items", size=20))
        except Exception:  # noqa: BLE001 - older servers
            found = []
        return found or self._items(self._get("/library/onDeck", size=20))

    def _item(self, key: str) -> dict[str, Any]:
        root = self._get(f"/library/metadata/{key}", {"includeOnDeck": 1})
        el = next((e for e in root if e.tag in ("Video", "Directory")), None)
        item = logic.compact(el) if el is not None else None
        if el is None or item is None:
            raise PlexError("That isn't in Plex anymore.")
        self.pics[item["id"]] = logic.pictures(el)
        item |= {"summary": el.attrib.get("summary") or "", "tagline": el.attrib.get("tagline") or "",
                 "genres": logic.tags(el, "Genre", 4), "cast": logic.tags(el, "Role", 6)}
        if item["type"] == "show":
            episodes = []
            for e in self._get(f"/library/metadata/{key}/allLeaves").findall("Video"):
                if one := logic.compact(e):
                    self.pics[one["id"]] = logic.pictures(e)
                    episodes.append(one | {"summary": (e.attrib.get("summary") or "")[:400]})
            item["seasons"] = logic.seasons(episodes)
            deck = el.find("OnDeck/Video")
            item["next"] = (logic.compact(deck) if deck is not None else None) or next((e for e in episodes if e["season"] and not e["seen"]), None) or (episodes[0] if episodes else None)
        return item

    # ------------------------------------------------------------------ for the wall

    def dress(self, items: list[dict[str, Any]], *kinds: str) -> list[dict[str, Any]]:
        """Add picture addresses and hearts."""
        return [i | {k: url for k in kinds if (url := self.picture(i["id"], k))} | {"favorite": i["id"] in self.favorites} for i in items]

    def picture(self, key: str, kind: str) -> str | None:
        """A signed address. The same one for a day, so the browser keeps the picture."""
        path = (self.pics.get(key) or {}).get(kind)
        if not path:
            return None
        url = f"/api/penny/plex_image/{key}/{kind}"
        # The path ends in the time the picture was changed.
        version = path.rsplit("/", 1)[-1]
        if (hit := self.signed.get(url + version)) and time.monotonic() - hit[0] < SIGNED.total_seconds() / 2:
            return hit[1]
        signed = async_sign_path(self.hass, url, SIGNED, use_content_user=True)
        self.signed[url + version] = (time.monotonic(), signed)
        return signed

    async def image(self, key: str, kind: str) -> tuple[bytes, str]:
        """The picture, made small by the Plex server."""
        name = f"{key}/{kind}"
        if hit := self.images.get(name):
            self.images.move_to_end(name)
            return hit
        path = (self.pics.get(key) or {}).get(kind)
        if not path:
            raise web.HTTPNotFound
        width, height = SIZES[kind]
        url = self.server().transcodeImage(path, height, width, imageFormat="jpeg")
        async with async_get_clientsession(self.hass, verify_ssl=True).get(url, timeout=20) as r:
            if r.status != 200 or not r.content_type.startswith("image/"):
                raise web.HTTPNotFound
            data = (await r.read(), r.content_type)
        self.images[name] = data
        while len(self.images) > IMAGES:
            self.images.popitem(last=False)
        return data

    async def home(self) -> dict[str, Any]:
        """The first screen."""
        going, movies, shows = await asyncio.gather(self._run(self._continue), self.library("movies"), self.library("shows"))
        new = lambda items: sorted(items, key=lambda i: -i["added"])[:18]  # noqa: E731
        known = {i["id"]: i for i in [*movies, *shows]}
        hearts = [known.get(k, v) for k, v in sorted(self.favorites.items(), key=lambda f: -f[1].get("at", 0))]
        return {"continue": self.dress(going[:12], "still", "poster"), "movies": self.dress(new(movies), "poster"),
                "shows": self.dress(new(shows), "poster"), "favorites": self.dress(hearts, "poster"),
                "counts": {"movies": len(movies), "shows": len(shows)}}

    async def listing(self, kind: str, sort: str, genre: str, unseen: bool) -> dict[str, Any]:
        """A whole library."""
        keys = (await self._kept("sections", self._sections))[kind]
        items = await self._kept(f"genre-{kind}-{genre}", self._by_genre, keys, kind, genre) if genre else await self.library(kind)
        if unseen:
            items = [i for i in items if not i["seen"]]
        if sort != "title":
            field = {"added": "added", "year": "year", "score": "score"}[sort]
            items = sorted(items, key=lambda i: -(i.get(field) or 0))
        return {"items": self.dress(items, "poster"), "genres": [g["name"] for g in await self._kept(f"genres-{kind}", self._genres, keys)]}

    async def find(self, query: str) -> list[dict[str, Any]]:
        """Films and series with these words in the title; else the closest one."""
        everything = [*await self.library("movies"), *await self.library("shows")]
        words = logic._norm(query).split()  # noqa: SLF001
        hits = [i for i in everything if words and all(w in logic._norm(i["title"]) for w in words)]  # noqa: SLF001
        hits.sort(key=lambda i: (not logic._norm(i["title"]).startswith(" ".join(words)), i["title"]))  # noqa: SLF001
        if not hits and (one := logic.best(query, everything)):
            hits = [one]
        return hits

    async def item(self, key: str) -> dict[str, Any]:
        """One film or series, in full."""
        item = await self._run(self._item, key)
        out = self.dress([item], "poster", "art")[0]
        for season in out.get("seasons", []):
            season["episodes"] = self.dress(season["episodes"], "still")
        return out

    async def set_favorite(self, key: str, on: bool) -> None:
        """Bookmark it, or not any more."""
        if on:
            item = await self._run(self._item, key)
            self.favorites[key] = {k: item[k] for k in ("id", "type", "title", "year", "minutes", "seen", "added") if k in item} | {"at": int(time.time())}
        else:
            self.favorites.pop(key, None)
        await self.store.async_save({"favorites": self.favorites})
        self.tell()

    # ------------------------------------------------------------------ the TV

    @callback
    def tell(self, state: str | None = None, **more: Any) -> None:
        """Show what is happening."""
        if state:
            self.state = {"state": state, **more}
        attrs = {k: v for k, v in self.state.items() if k != "state"}
        self.hass.states.async_set(SENSOR, self.state["state"], attrs | {"friendly_name": "Penny Plex", "icon": "mdi:plex", "favorites": len(self.favorites)})

    def _tv(self) -> tuple[str, list[str]]:
        """Its address on the home network, and the hardware address the wake packet is made of."""
        entry = er.async_get(self.hass).async_get(TV)
        if not entry:
            return "", []
        device = dr.async_get(self.hass).async_get(entry.device_id) if entry.device_id else None
        config = self.hass.config_entries.async_get_entry(entry.config_entry_id) if entry.config_entry_id else None
        macs = [v for k, v in (device.connections if device else ()) if k == dr.CONNECTION_NETWORK_MAC]
        return str(config.data.get("host", "")) if config else "", macs

    @staticmethod
    def _wake(host: str, macs: list[str]) -> None:
        """The packet that turns a TV on over the network: to the TV itself and to everybody, many times, since Wi-Fi drops some."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for address in logic.wake_addresses(host):
                for mac in macs:
                    packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
                    for _ in range(8):
                        try:
                            s.sendto(packet, (address, 9))
                        except OSError:
                            break

    async def _power(self, host: str) -> str:
        """What the TV itself says: on, standby, or nothing. Home Assistant looks only every few seconds."""
        try:
            async with async_get_clientsession(self.hass).get(f"http://{host}:8001/api/v2/", timeout=aiohttp.ClientTimeout(total=2)) as r:
                return str((await r.json(content_type=None))["device"].get("PowerState", ""))
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError, KeyError, TypeError):
            return ""

    async def _press_power(self) -> None:
        """The power button of its remote, over the network. It toggles, so only right after the TV said standby, and never late."""
        try:
            async with asyncio.timeout(6):
                await self.hass.services.async_call("remote", "send_command", {"entity_id": TV_REMOTE, "command": "KEY_POWER"}, blocking=True)
        except (HomeAssistantError, TimeoutError) as err:
            _LOGGER.info("Penny Plex: the TV didn't take the power button (%s)", type(err).__name__)

    async def _turn_on(self) -> bool:
        """Turn the TV on. This one answers in standby and takes its power button; one in deep sleep needs the packet first."""
        host, macs = self._tv()
        pressed = -99
        for n in range(40):
            power = await self._power(host) if host else ""
            if power == "on" or (not power and self._tv_on()):
                return True
            if power == "standby" and n - pressed >= 12:
                pressed = n
                await self._press_power()
            elif not power and n % 5 == 0:
                await self.hass.async_add_executor_job(self._wake, host, macs)
            await asyncio.sleep(1)
        return False

    def _tv_on(self) -> bool:
        s = self.hass.states.get(TV)
        return bool(s and s.state not in ("off", "unavailable", "unknown", "standby"))

    def _player(self) -> str | None:
        """The TV's own video receiver (DLNA), as Home Assistant knows it."""
        host = self._tv()[0]
        for entry in er.async_get(self.hass).entities.values():
            if entry.platform == "dlna_dmr" and entry.domain == "media_player" and entry.config_entry_id:
                config = self.hass.config_entries.async_get_entry(entry.config_entry_id)
                if config and host and f"//{host}:" in str(config.data.get("url", "")):
                    return entry.entity_id
        return None

    def _stream(self, key: str, offset: int, convert: bool) -> dict[str, Any]:
        """Where the TV gets the video from: the file itself, or a version Plex converts while playing."""
        server = self.server()
        root = self._get(f"/library/metadata/{key}")
        el = root.find("Video")
        found = logic.file_of(el) if el is not None else None
        if not found:
            raise PlexError("Plex has no video file for this.")
        token = server.createToken() or server._token  # noqa: SLF001 - one that runs out by itself, not the family's own
        if found["direct"] and not convert:
            return found | {"url": f"{server.url(found['key'])}?X-Plex-Token={token}", "converted": False}
        query = urlencode({"path": f"/library/metadata/{key}", "mediaIndex": 0, "partIndex": 0, "protocol": "http", "offset": offset // 1000, "fastSeek": 1,
                           "directPlay": 0, "directStream": 1, "videoQuality": 100, "maxVideoBitrate": 20000, "videoResolution": "1920x1080", "subtitles": "none",
                           "session": secrets.token_hex(8), "X-Plex-Client-Identifier": "penny-wall", "X-Plex-Product": "Penny", "X-Plex-Platform": "Chrome",
                           "X-Plex-Token": token})
        return found | {"url": f"{server.url('/video/:/transcode/universal/start.mkv')}?{query}", "converted": True, "mime": "video/x-matroska", "container": "mkv", "size": 0}

    async def _offer(self, stream: dict[str, Any]) -> str:
        """An address on the Pi, for the TV alone."""
        name = secrets.token_urlsafe(16)
        self.streams[name] = stream | {"for": self._tv()[0], "pace": logic.pace(stream["size"], stream["ms"])}
        while len(self.streams) > 4:
            self.streams.popitem(last=False)
        ip = await network.async_get_source_ip(self.hass, target_ip=self._tv()[0])
        return f"http://{ip}:{self.hass.http.server_port}/api/penny/plex_stream/{name}/video.{stream['container'] or 'mp4'}"

    async def _until(self, player: str, states: tuple[str, ...], seconds: int) -> bool:
        for _ in range(seconds * 2):
            s = self.hass.states.get(player)
            if s and s.state in states:
                return True
            await asyncio.sleep(0.5)
        return False

    async def _call(self, service: str, **data: Any) -> None:
        await self.hass.services.async_call("media_player", service, data, blocking=True)

    async def _jump(self, player: str, at: float) -> bool:
        """Go to a moment, in seconds."""
        entry = er.async_get(self.hass).async_get(player)
        config = self.hass.config_entries.async_get_entry(entry.config_entry_id) if entry and entry.config_entry_id else None
        where = str(config.data.get("url", "")) if config else ""
        session, wait = async_get_clientsession(self.hass), aiohttp.ClientTimeout(total=8)
        try:
            if not self.transport:
                async with session.get(where, timeout=wait) as r:
                    path = logic.transport_path(await r.text())
                if not path:
                    return False
                self.transport = urljoin(where, path)
            headers = {"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": '"urn:schemas-upnp-org:service:AVTransport:1#Seek"'}
            async with session.post(self.transport, data=logic.seek_message(at), headers=headers, timeout=wait) as r:
                if r.status != 200:
                    code = re.search(r"<errorCode>(\d+)", await r.text())
                    _LOGGER.info("Penny Plex: the TV won't jump: %s %s", r.status, code and code[1])
                return r.status == 200
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError, SyntaxError) as err:
            _LOGGER.info("Penny Plex: no jump: %s", type(err).__name__)
            return False

    def _place(self, player: str, base: int) -> tuple[str, int]:
        """Playing or not, and how far, in milliseconds."""
        s = self.hass.states.get(player)
        if s is None:
            return "unavailable", self.at
        at, when = s.attributes.get("media_position"), s.attributes.get("media_position_updated_at")
        if at is not None and s.state in ("playing", "paused"):
            if s.state == "playing" and when:
                at += max(0, (dt_util.utcnow() - when).total_seconds())
            self.at = base + int(at * 1000)
        return s.state, self.at

    def _report(self, key: str, state: str, at: int, duration: int) -> None:
        """Tell Plex how far it is, so every other player can go on from there."""
        self.server().query(f"/:/timeline?ratingKey={key}&key=/library/metadata/{key}&identifier=com.plexapp.plugins.library&time={at}&state={state}&duration={duration}",
                            headers={"X-Plex-Client-Identifier": "penny-wall", "X-Plex-Product": "Penny", "X-Plex-Device-Name": "Penny"})

    async def _start(self, player: str, item: dict[str, Any], offset: int, convert: bool) -> int | None:
        """Send it to the TV. Returns where its clock starts counting, or None when the TV doesn't play it."""
        stream = await self._run(self._stream, item["id"], offset, convert)
        url = await self._offer(stream)
        _LOGGER.info("Penny Plex: %s %s/%s, converted: %s", stream["container"], stream["video"], stream["audio"], stream["converted"])
        try:
            await self._call("play_media", entity_id=player, media_content_id=url, media_content_type=stream["mime"], extra={"title": logic.spoken(item)})
        except HomeAssistantError as err:
            _LOGGER.info("Penny Plex: the TV refused: %s", type(err).__name__)
            return None
        if not await self._until(player, ("playing",), 25):
            return None
        await asyncio.sleep(5)  # one it can't read stops again at once
        if self.hass.states.get(player).state not in ("playing", "paused", "buffering"):
            return None
        if stream["converted"]:
            return offset
        if offset > 10000:
            for _ in range(3):  # not before it has read enough
                if await self._jump(player, offset / 1000):
                    break
                await asyncio.sleep(3)
        return 0

    async def _play(self, item: dict[str, Any], offset: int) -> None:
        info: dict[str, Any] = {"id": item["id"], "title": logic.spoken(item)}
        duration = int(item.get("minutes") or 0) * 60000
        started = False
        try:
            # The TV's own word: Home Assistant can be ten seconds behind.
            power = await self._power(self._tv()[0])
            if power != "on" and (power or not self._tv_on()):
                self.tell("waking", **info, message=f"Turning on the {TV_NAME}")
                if not await self._turn_on():
                    raise PlexError(f"I couldn't turn on the {TV_NAME}. Turn it on with the remote and tap play again. If it asks about Home Assistant, choose Allow.")
            self.tell("starting", **info, message=f"Starting it on the {TV_NAME}")
            if not (player := self._player()):
                raise PlexError(f"The {TV_NAME} isn't set up to receive videos.")
            if not await self._until(player, ("idle", "playing", "paused", "on", "buffering"), 60):
                raise PlexError(f"The {TV_NAME} is on, but it isn't ready for videos yet. Try again in a minute.")
            self.at = offset
            base = await self._start(player, item, offset, False)
            if base is None:
                self.tell("starting", **info, message="One moment, converting it for the TV")
                base = await self._start(player, item, offset, True)
            if base is None:
                raise PlexError(f"The {TV_NAME} couldn't play this one.")
            started, quiet, shown = True, 0, ""
            self.now = {"player": player, "base": base}
            for n in range(6 * 60 * 60 // 5):
                if n % 2 == 0:
                    await self.hass.services.async_call("homeassistant", "update_entity", {"entity_id": player}, blocking=True)
                state, at = self._place(player, base)
                quiet = 0 if state in ("playing", "paused", "buffering") else quiet + 1
                if quiet >= 3:
                    break
                word = "paused" if state == "paused" else "playing"
                if not quiet and (word != shown or n % 2 == 0):
                    self.tell(word, **info, message=f"{word.capitalize()} on the {TV_NAME}", position=at // 1000, duration=duration // 1000)
                    if word != shown or n % 4 == 0:
                        await self.hass.async_add_executor_job(self._quietly, item["id"], word, at, duration)
                    shown = word
                await asyncio.sleep(5)
            self.tell("idle")
        except asyncio.CancelledError:
            raise
        except (PlexError, HomeAssistantError) as err:
            self.tell("failed", **info, message=str(err) if isinstance(err, PlexError) else f"The {TV_NAME} didn't answer.")
        except Exception:
            _LOGGER.exception("Penny Plex: playing failed")
            self.tell("failed", **info, message="Something went wrong starting it.")
        finally:
            self.now = {}
            if started:
                self.kept.clear()
                self.hass.async_add_executor_job(self._quietly, item["id"], "stopped", self.at, duration)

    def _quietly(self, *what: Any) -> None:
        try:
            self._report(*what)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Penny Plex: progress not saved: %s", type(err).__name__)

    async def play(self, key: str, title: str, from_start: bool) -> dict[str, Any]:
        """Start playing, by id or by what was said."""
        if not key:
            found = logic.best(title, [*await self.library("movies"), *await self.library("shows")])
            if not found:
                near = [i["title"] for i in (await self.find(title))[:4]]
                return {"say": f"I can't find {title} in Plex." + (f" There is {', '.join(near)}." if near else ""), "found": near}
            key = found["id"]
        item = await self._run(self._item, key)
        if item["type"] == "show":
            if not item.get("next"):
                raise PlexError("There are no episodes to play.")
            item = item["next"]
        if self.playing and not self.playing.done():
            self.playing.cancel()
        offset = 0 if from_start or not item.get("progress") else int(item["progress"] * item["minutes"] * 60000)
        self.playing = self.hass.async_create_background_task(self._play(item, offset), "penny_plex_play")
        return {"say": f"Putting {logic.spoken(item)} on the {TV_NAME}.", "id": item["id"], "title": logic.spoken(item)}

    async def control(self, do: str) -> None:
        """Pause, go on, stop, half a minute back or forward."""
        player = self.now.get("player") or self._player()
        if not player:
            raise PlexError(f"Nothing is playing on the {TV_NAME}.")
        try:
            if do in ("back", "forward"):
                # Several taps are one jump: a second one while the TV is still looking for the first makes it stop.
                self.jump += 30000 if do == "forward" else -30000
                mine = self.jumps = self.jumps + 1
                await asyncio.sleep(0.9)
                if mine != self.jumps:
                    return
                by, self.jump = self.jump, 0
                if not await self._jump(player, max(0, self._place(player, 0)[1] + by) / 1000):
                    raise PlexError(f"The {TV_NAME} can't jump in this one.")
                await self.hass.services.async_call("homeassistant", "update_entity", {"entity_id": player}, blocking=True)
            else:
                await self._call({"pause": "media_pause", "resume": "media_play", "stop": "media_stop"}[do], entity_id=player)
        except HomeAssistantError as err:
            raise PlexError(f"The {TV_NAME} didn't do that.") from err
        if do == "stop":
            self.tell("idle")
        elif do in ("pause", "resume") and self.state.get("id"):
            self.tell("paused" if do == "pause" else "playing", **{k: v for k, v in self.state.items() if k != "state"} | {"message": f"{'Paused' if do == 'pause' else 'Playing'} on the {TV_NAME}"})


class PlexStream(HomeAssistantView):
    """Hands the TV the video. It only plays plain http, and the Plex server is far away and encrypted, so the Pi stands in between.

    No sign-in, because a TV can't: the address is random, only made when somebody presses play, and only the TV may use it.
    """

    url = "/api/penny/plex_stream/{name}/{file}"
    name = "api:penny:plex_stream"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        """Look the module up per request."""
        self.hass = hass

    def _find(self, name: str) -> dict[str, Any]:
        plex: Plex | None = self.hass.data.get(DATA)
        if plex is None or not (stream := plex.streams.get(name)):
            raise web.HTTPNotFound
        return stream

    @staticmethod
    def _headers(stream: dict[str, Any]) -> dict[str, str]:
        seek = "00" if stream["converted"] else "01"
        return {"Content-Type": stream["mime"], "Accept-Ranges": "none" if stream["converted"] else "bytes", "transferMode.dlna.org": "Streaming",
                "contentFeatures.dlna.org": f"DLNA.ORG_OP={seek};DLNA.ORG_CI={int(stream['converted'])};DLNA.ORG_FLAGS=01700000000000000000000000000000"}

    async def head(self, request: web.Request, name: str, file: str) -> web.Response:
        """What it is."""
        stream = self._find(name)
        headers = self._headers(stream)
        if stream["size"]:
            headers["Content-Length"] = str(stream["size"])
        return web.Response(headers=headers)

    async def get(self, request: web.Request, name: str, file: str) -> web.StreamResponse:
        """The video, or the part of it the TV asks for."""
        stream = self._find(name)
        if (request.remote or "").removeprefix("::ffff:") != stream["for"]:
            _LOGGER.warning("Penny Plex: only the TV may fetch the video, not %s", request.remote)
            raise web.HTTPNotFound
        ask = {"Range": request.headers["Range"]} if "Range" in request.headers and not stream["converted"] else {}
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=60)
        out: web.StreamResponse | None = None
        try:
            async with async_get_clientsession(self.hass).get(stream["url"], headers=ask, timeout=timeout) as source:
                if source.status not in (200, 206):
                    _LOGGER.warning("Penny Plex: the Plex server answered %s", source.status)
                    raise web.HTTPBadGateway
                headers = self._headers(stream) | {k: source.headers[k] for k in ("Content-Length", "Content-Range") if k in source.headers}
                out = web.StreamResponse(status=source.status, headers=headers)
                await out.prepare(request)
                # A steady flow, not as fast as it goes: big bursts are what the Pi's Wi-Fi gets stuck on.
                begun, sent = time.monotonic(), 0
                async for chunk in source.content.iter_chunked(65536):
                    await out.write(chunk)
                    sent += len(chunk)
                    if (ahead := (sent - AHEAD) / stream["pace"] - (time.monotonic() - begun)) > 0:
                        await asyncio.sleep(min(ahead, 2))
                await out.write_eof()
                return out
        except (aiohttp.ClientConnectionError, ConnectionResetError, TimeoutError) as err:
            _LOGGER.debug("Penny Plex: the stream ended: %s", type(err).__name__)  # the TV hangs up when it jumps or stops
            if out is not None and out.prepared:
                return out
            raise web.HTTPBadGateway from err


class PlexImage(HomeAssistantView):
    """Small posters for the wall."""

    url = "/api/penny/plex_image/{key}/{kind}"
    name = "api:penny:plex_image"

    def __init__(self, hass: HomeAssistant) -> None:
        """Look the module up per request: it is made anew when the integration reloads."""
        self.hass = hass

    async def get(self, request: web.Request, key: str, kind: str) -> web.Response:
        """One picture."""
        plex: Plex | None = self.hass.data.get(DATA)
        if plex is None or kind not in SIZES:
            raise web.HTTPNotFound
        try:
            body, mime = await plex.image(key, kind)
        except (PlexError, TimeoutError, OSError) as err:
            raise web.HTTPNotFound from err
        return web.Response(body=body, content_type=mime, headers={"Cache-Control": "private, max-age=604800"})


async def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Set up the sensor, the service and the pictures."""
    plex = Plex(hass)
    plex.favorites = ((await plex.store.async_load()) or {}).get("favorites", {})
    hass.data[DATA] = plex
    if not hass.data.get(f"{DATA}_view"):
        hass.data[f"{DATA}_view"] = True
        hass.http.register_view(PlexImage(hass))
        hass.http.register_view(PlexStream(hass))
    plex.tell("idle")

    async def handle(call: ServiceCall) -> dict[str, Any]:
        d = call.data
        try:
            match d["action"]:
                case "home":
                    return await plex.home()
                case "list":
                    return await plex.listing(d["library"], d["sort"], d.get("genre", ""), d["unseen"])
                case "search":
                    return {"items": plex.dress((await plex.find(d.get("query", "")))[:60], "poster")}
                case "item":
                    return await plex.item(d["id"])
                case "favorite":
                    await plex.set_favorite(d["id"], d["on"])
                    return {"favorite": d["id"] in plex.favorites}
                case "play":
                    return await plex.play(d.get("id", ""), d.get("title", ""), d["from_start"])
                case _:
                    await plex.control(d["do"])
                    return {"say": {"pause": "Paused.", "resume": "Playing.", "stop": "Stopped."}.get(d["do"], "Okay.")}
        except PlexError as err:
            return {"error": str(err), "say": str(err)}

    hass.services.async_register(DOMAIN, SERVICE, handle, schema=vol.Schema({
        vol.Required("action"): vol.In(("home", "list", "search", "item", "favorite", "play", "control")),
        vol.Optional("library", default="movies"): vol.In(("movies", "shows")),
        vol.Optional("sort", default="title"): vol.In(SORTS),
        vol.Optional("genre"): cv.string,
        vol.Optional("unseen", default=False): cv.boolean,
        vol.Optional("query"): cv.string,
        vol.Optional("id"): vol.All(cv.string, vol.Match(r"^\d*$")),
        vol.Optional("title"): cv.string,
        vol.Optional("on", default=True): cv.boolean,
        vol.Optional("from_start", default=False): cv.boolean,
        vol.Optional("do", default="pause"): vol.In(("pause", "resume", "stop", "back", "forward")),
    }), supports_response=SupportsResponse.ONLY)

    @callback
    def cleanup() -> None:
        if plex.playing:
            plex.playing.cancel()
        hass.data.pop(DATA, None)
        hass.states.async_remove(SENSOR)
        hass.services.async_remove(DOMAIN, SERVICE)

    entry.async_on_unload(cleanup)
