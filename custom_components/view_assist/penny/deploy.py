"""Penny: what is merged on GitHub installs itself, and pull requests can be merged from the wall.

Two apps are looked after: the wall screen (penny-beacon, an app the Supervisor pulls) and Penny's own code (this
integration, through the Marketplace). Every few minutes the version on `main` is compared with the one running here.
A newer one is installed when it is ready and nothing is going on:

    wall screen:  ready once its image is on ghcr.io (GitHub builds it only after the tests pass). Installed by the
                  Supervisor, then the wall reloads.
    Penny:        ready once GitHub moved the branch `released` to the same commit as `main` (only after the tests
                  pass). Installed by the Marketplace, looked over, written to disk, then Home Assistant restarts.

"Nothing going on" means no timers, nobody talking to Penny, no film from Penny on the TV, nobody busy at the wall, and
everything in `wait_for` off.

Merging from the wall goes over a websocket command, not a service: Home Assistant shows the data of a service call to
everything that listens to its events, and this one carries the PIN.

    view_assist/penny_deploy   action: list | merge (repo, number, sha, pin) | hold | latest | install

`latest` looks at GitHub at once and says what is new and what it would wait for. `install` installs that without waiting
for a quiet moment (the button on the wall). It takes no PIN: only what is merged and passed its tests can be installed.

`merge` checks the PIN here (five wrong ones close it for a while, also over a restart) and only merges the exact commit
that was shown. Only branches of our own repositories count, never somebody's fork.

`sensor.penny_deploy`: idle | building | waiting | installing | restarting | failed, with attributes app, version, reason.
Event `penny_deploy`: {status: ask | done | failed | locked, app, version, titles, error}.

The GitHub key and the PIN are in /config/view_assist/penny_deploy.yaml (created on first start, typed in by the owner,
read on every use, never logged). Without them new versions still install themselves; only merging from the wall is off.
"""

from __future__ import annotations

import ast
import asyncio
import hmac
import json
import logging
import os
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import aiohttp
import voluptuous as vol
import yaml

from homeassistant.components import websocket_api
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

KEY = f"{DOMAIN}_penny_deploy"
EVENT = "penny_deploy"
SENSOR = "sensor.penny_deploy"
COMMAND = f"{DOMAIN}/penny_deploy"
CONFIG_FILE = "view_assist/penny_deploy.yaml"
DEFAULT_CONFIG = """\
# What is merged on GitHub installs itself (penny-view-assist penny/deploy.py).
# Used at once, no restart needed. Never copy this file into a repository.

# false: nothing installs itself.
auto: true

# To merge from the wall, fill in both.
# github_token: a fine-grained token for penny-beacon and penny-view-assist only, with read and write for
#   Contents and Pull requests (github.com > Settings > Developer settings).
# pin: four digits or more, between the quotes.
github_token: ""
pin: ""

# Things that must be off before anything is installed, for example a switch that keeps a sound playing.
wait_for: []
"""

API = "https://api.github.com"
BEACON, PENNY = "jgrana/penny-beacon", "jgrana/penny-view-assist"
APPS = {BEACON: "Wall screen", PENNY: "Penny"}
VERSION_FILE = {BEACON: "penny_beacon/config.yaml", PENNY: f"custom_components/{DOMAIN}/manifest.json"}
IMAGE = "jgrana/penny-beacon"  # on ghcr.io
WALL = "haos_kiosk"  # Browser Mod id of the wall

POLL = timedelta(minutes=5)
HURRY = 30  # seconds between looks after a merge from the wall
HURRY_FOR = timedelta(minutes=20)
FORCE_FOR = timedelta(minutes=20)  # how long "install now" counts, also over the restart in between
SETTLE = 40  # seconds between installing Penny's code and restarting: a power cut right after once lost the folder
ASK_WAIT = 3  # seconds the wall gets to say that somebody is using it
UPDATE_WAIT = 900
TRIES, LOCK = 5, timedelta(minutes=15)
PR_TTL = timedelta(seconds=20)
# Pictures in a pull request that the wall may load: only from our own repositories.
PICTURE = re.compile(r"!\[([^\]\n]*)\]\((https://raw\.githubusercontent\.com/jgrana/penny-(?:beacon|view-assist)/[\w./%-]+\.(?:png|jpe?g|gif|webp))\)")


def load_config(path: Path) -> dict[str, Any]:
    """The settings; creates the file the first time."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
        path.chmod(0o600)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        # The parser's message can quote the line with the token, so it is not logged.
        _LOGGER.error("Penny deploy: %s is not valid YAML", CONFIG_FILE)
        data = {"auto": False}
    data = data if isinstance(data, dict) else {}
    pin = str(data.get("pin") or "").strip()
    wait = data.get("wait_for")
    return {
        "auto": data.get("auto") is not False,
        "token": str(data.get("github_token") or "").strip(),
        "pin": pin if re.fullmatch(r"\d{4,12}", pin) else "",
        "wait_for": [str(e) for e in wait] if isinstance(wait, list) else [],
    }


def number(version: str) -> tuple[int, ...]:
    """1.74.0-penny.54 -> (1, 74, 0, 54), so that versions can be compared."""
    return tuple(int(n) for n in re.findall(r"\d+", version or ""))


def version_in(repo: str, text: str) -> str:
    if repo == PENNY:
        return str(json.loads(text).get("version") or "")
    found = re.search(r'^version:\s*"?([^"\s]+)"?', text, re.M)
    return found[1] if found else ""


def tidy_body(body: str) -> tuple[str, list[dict[str, str]]]:
    """A pull request's text without what only matters on GitHub, and its pictures."""
    text = (body or "").replace("\r", "")
    pictures = [{"alt": alt, "url": url} for alt, url in PICTURE.findall(text)]
    text = re.sub(r"<details>.*?</details>", "", text, flags=re.S)
    text = re.sub(r"!\[[^\]\n]*\]\([^)\n]*\)", "", text)
    text = re.sub(r"\[([^\]\n]+)\]\([^)\n]*\)", r"\1", text)
    text = re.sub(r"<[^>\n]+>", "", text)
    text = "\n".join(line for line in text.split("\n")
                     if not re.match(r"^[\W_]*(Penny-Request:|Generated (with|by) |https://claude\.ai/)", line))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:6000], pictures[:4]


def checks_state(runs: list[dict[str, Any]]) -> str:
    """ok | running | failed | none"""
    if not runs:
        return "none"
    if any(r.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required") for r in runs):
        return "failed"
    return "ok" if all(r.get("status") == "completed" for r in runs) else "running"


def look_over(folder: Path) -> str | None:
    """What is wrong with the installed code; None when every file can be read. Then make sure it is on the disk."""
    files = list(folder.rglob("*.py"))
    if len(files) < 10 or not (folder / "manifest.json").exists():
        return "files are missing"
    for f in files:
        try:
            ast.parse(f.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError, OSError) as err:
            return f"{f.name} can't be read ({type(err).__name__})"
    os.sync()
    return None


def _stamp() -> str:
    """Now, the way GitHub writes it, so the two can be compared."""
    return dt_util.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


class NotNow(Exception):
    """Something is going on; try again later."""


class Failed(Exception):
    """Said to the owner."""


class Refused(Exception):
    """Said at the wall."""


class Deploy:
    def __init__(self, hass: HomeAssistant, running: str) -> None:
        self.hass = hass
        self.running = running  # the version of this code that is running
        self.store: Store = Store(hass, 1, f"{DOMAIN}.penny_deploy", private=True)
        self.data: dict[str, Any] = {}
        self.lock = asyncio.Lock()
        self.merging = asyncio.Lock()
        self.held = False
        self.expect: set[str] = set()  # merged from the wall, not installed yet
        self.hurry_until = dt_util.utcnow()
        self.prs: tuple[Any, list[dict[str, Any]]] = (None, [])
        self.seen: tuple[Any, dict[str, Any]] = (None, {})  # the last answer to `latest`
        self.known: dict[str, str] = {}  # versions `latest` found; the address `check` reads can be minutes behind
        self.cancel_hurry: Any = None
        self.state = "idle"

    async def load(self) -> None:
        self.data = await self.store.async_load() or {}
        done = self.data.setdefault("done", {})
        for repo in APPS:
            done.setdefault(repo, _stamp())
        self.publish("idle")

    async def config(self) -> dict[str, Any]:
        return await self.hass.async_add_executor_job(load_config, Path(self.hass.config.path(CONFIG_FILE)))

    @callback
    def publish(self, state: str, repo: str = "", version: str = "", reason: str = "") -> None:
        self.state = state
        self.hass.states.async_set(SENSOR, state, {
            "friendly_name": "Penny: updates", "icon": "mdi:rocket-launch-outline",
            "app": APPS.get(repo, ""), "repo": repo, "version": version, "reason": reason})

    # ---------------------------------------------------------------- GitHub

    async def _github(self, path: str, token: str = "", method: str = "GET", raw: bool = False, body: Any = None) -> Any:
        """The token only ever goes to api.github.com."""
        headers = {"Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with async_get_clientsession(self.hass).request(
            method, f"{API}/{path}", headers=headers, json=body,
            timeout=aiohttp.ClientTimeout(total=30), allow_redirects=False,
        ) as resp:
            if resp.status in (401, 403) and token:
                raise Refused("GitHub didn't accept the key. It may have run out, or miss a permission.")
            if method != "GET" and resp.status in (404, 405, 409, 422):
                raise Refused({405: "GitHub can't merge this one by itself. It needs a fix first.",
                               409: "The change is not the one you looked at any more. Have another look."}
                              .get(resp.status, "GitHub said no."))
            resp.raise_for_status()
            return await (resp.text() if raw else resp.json())

    async def wanted(self, repo: str, fresh: bool = False) -> str:
        """The version on main. The raw address isn't counted against GitHub's limit; it can be five minutes behind."""
        token = (await self.config())["token"]
        if token or fresh:
            return version_in(repo, await self._github(f"repos/{repo}/contents/{VERSION_FILE[repo]}?ref=main", token, raw=True))
        async with async_get_clientsession(self.hass).get(
            f"https://raw.githubusercontent.com/{repo}/main/{VERSION_FILE[repo]}", timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            resp.raise_for_status()
            return version_in(repo, await resp.text())

    async def tested(self) -> bool:
        """GitHub moves `released` along with main only after the tests passed."""
        token = (await self.config())["token"]
        shas = [(await self._github(f"repos/{PENNY}/git/ref/heads/{b}", token))["object"]["sha"] for b in ("main", "released")]
        return shas[0] == shas[1]

    async def image_ready(self, version: str) -> bool:
        session = async_get_clientsession(self.hass)
        timeout = aiohttp.ClientTimeout(total=20)
        async with session.get(f"https://ghcr.io/token?scope=repository:{IMAGE}:pull", timeout=timeout) as resp:
            resp.raise_for_status()
            token = (await resp.json())["token"]
        async with session.get(f"https://ghcr.io/v2/{IMAGE}/manifests/{version}", timeout=timeout, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, "
                      "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json",
        }) as resp:
            if resp.status == 404:
                return False
            resp.raise_for_status()
            return True

    async def titles(self, repo: str) -> list[str]:
        """What was merged since the last time something was installed here."""
        since = (self.data.get("done") or {}).get(repo)
        try:
            pulls = await self._github(f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=10")
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return []
        return [p["title"] for p in pulls if p.get("merged_at") and since and p["merged_at"] > since][:5]

    async def news(self, repo: str) -> list[str]:
        """What is in an update, in the words of its changes. Not everything comes as a pull request."""
        if found := await self.titles(repo):
            return found
        since = (self.data.get("done") or {}).get(repo)
        if not since:
            return []
        try:
            commits = await self._github(f"repos/{repo}/commits?sha=main&since={since}&per_page=20")
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return []
        lines = [str(c["commit"]["message"]).split("\n")[0] for c in commits]
        return [t for t in lines if not t.startswith(("Merge ", "Version "))][:5]

    async def latest(self) -> dict[str, Any]:
        """Look now, and say what is new, whether it is ready, and what an ordinary install would wait for."""
        at, out = self.seen
        if not at or dt_util.utcnow() - at > PR_TTL:
            out = {"updates": [], "have": {}}
            for repo, have, ready in ((PENNY, self._have_penny, self._penny_ready), (BEACON, self._have_beacon, self.image_ready)):
                mine, version = await have(), await self.wanted(repo, fresh=True)
                out["have"][APPS[repo]] = mine
                if not mine or not version or number(version) <= number(mine):
                    continue
                self.known[repo] = version
                out["updates"].append({"repo": repo, "app": APPS[repo], "version": version, "ready": await ready(version), "titles": await self.news(repo)})
            self.seen = (dt_util.utcnow(), out)
        busy = ""
        try:
            await self.quiet(await self.config(), ask=False)
        except NotNow as err:
            busy = str(err)
        return {**out, "busy": busy}

    async def _penny_ready(self, _version: str) -> bool:
        return await self.tested()

    async def install(self) -> dict[str, Any]:
        """Somebody pressed the button: install what is new without waiting for a quiet moment."""
        out = await self.latest()
        if out["updates"]:
            self.data["force_until"] = (dt_util.utcnow() + FORCE_FOR).isoformat()
            await self.store.async_save(self.data)
            self.hurry(1)
        return out

    @property
    def forced(self) -> bool:
        until = dt_util.parse_datetime(self.data.get("force_until") or "")
        return bool(until and dt_util.utcnow() < until)

    # ---------------------------------------------------------------- is this a good moment

    async def quiet(self, conf: dict[str, Any], ask: bool = True) -> None:
        if ask and self.forced:
            return
        states = self.hass.states
        if any(s.state not in ("idle", "unavailable", "unknown") for s in states.async_all("assist_satellite")):
            raise NotNow("somebody is talking to Penny")
        if self.hass.services.has_service(DOMAIN, "get_timers"):
            found = await self.hass.services.async_call(DOMAIN, "get_timers", {}, blocking=True, return_response=True) or {}
            if found.get("result"):
                raise NotNow("a timer is running")
        plex = states.get("sensor.penny_plex")
        if plex and plex.state in ("waking", "starting", "playing", "paused"):
            raise NotNow("something is playing on the TV")
        test = states.get("sensor.penny_selftest")
        if test and test.state == "running":
            raise NotNow("Penny is testing herself")
        for entity in conf["wait_for"]:
            if (s := states.get(entity)) and s.state in ("on", "playing", "open", "active"):
                raise NotNow(f"{s.name} is on")
        if ask:
            self.held = False
            self.hass.bus.async_fire(EVENT, {"status": "ask"})
            await asyncio.sleep(ASK_WAIT)
            if self.held:
                raise NotNow("somebody is using the wall")

    # ---------------------------------------------------------------- installing

    async def check(self) -> None:
        """Compare, and install what is new. Penny's own code first: the wall may need what is new in it."""
        if self.lock.locked() or self.hass.state is not CoreState.running:
            return
        async with self.lock:
            stuck: tuple[str, str] | None = None
            unseen = False
            conf = await self.config()
            if not conf["auto"] and not self.forced:
                self.publish("idle")
                return
            for repo, have, install in ((PENNY, self._have_penny, self._install_penny), (BEACON, self._have_beacon, self._install_beacon)):
                version = ""
                try:
                    mine, version = await have(), await self.wanted(repo)
                    if (known := self.known.get(repo)) and version and number(known) > number(version):
                        version = known
                    if not mine or not version or number(version) <= number(mine):
                        continue
                    if (self.data.get("failed") or {}).get(repo) == version and not self.forced:
                        stuck = (repo, version)  # said once; the next version gets a new chance
                        continue
                    if not await install(version, conf):
                        self.publish("building", repo, version)
                        return
                    if self.state == "restarting":
                        return  # the other one is for after the restart
                except NotNow as err:
                    self.publish("waiting", repo, version, str(err))
                    return
                except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, Refused) as err:
                    _LOGGER.debug("Penny deploy: could not look at %s: %s", repo, type(err).__name__)
                    unseen = True
                    continue
                except Failed as err:
                    await self._failed(repo, version, str(err))
                    return
                except Exception as err:  # noqa: BLE001 - anything here has to reach the owner, not only the log
                    _LOGGER.exception("Penny deploy: %s %s", repo, version)
                    await self._failed(repo, version, type(err).__name__)
                    return
            if not unseen and self.data.pop("force_until", None):  # all of it is on
                await self.store.async_save(self.data)
            if stuck:
                self.publish("failed", *stuck, "it could not be installed")
            elif self.expect:
                self.publish("building", next(iter(self.expect)))
            else:
                self.publish("idle")

    async def _failed(self, repo: str, version: str, error: str) -> None:
        self.data.pop("restarting", None)
        self.data.pop("force_until", None)
        self.expect.discard(repo)
        self.data.setdefault("failed", {})[repo] = version
        await self.store.async_save(self.data)
        self.publish("failed", repo, version, error)
        self.hass.bus.async_fire(EVENT, {"status": "failed", "app": APPS[repo], "repo": repo, "version": version, "error": error})

    async def _done(self, repo: str, version: str) -> None:
        titles = await self.titles(repo)
        self.data.pop("restarting", None)
        self.expect.discard(repo)
        self.data["done"][repo] = _stamp()
        self.seen = (None, {})
        await self.store.async_save(self.data)
        self.publish("idle", repo, version)
        self.hass.bus.async_fire(EVENT, {"status": "done", "app": APPS[repo], "repo": repo, "version": version, "titles": titles})

    # Penny's own code

    async def _have_penny(self) -> str:
        return self.running

    def _folder(self) -> Path:
        return Path(self.hass.config.path("custom_components", DOMAIN))

    async def _on_disk(self) -> str:
        def read() -> str:
            return version_in(PENNY, (self._folder() / "manifest.json").read_text(encoding="utf-8"))
        return await self.hass.async_add_executor_job(read)

    async def _install_penny(self, version: str, conf: dict[str, Any]) -> bool:
        if not await self.tested():
            return False
        await self.quiet(conf)
        self.publish("installing", PENNY, version)
        if await self._on_disk() != version:
            await self._marketplace()
            if (now := await self._on_disk()) != version:
                # Something newer was pushed while this ran: the next look takes that one.
                raise NotNow(f"version {now or '?'} arrived instead")
        if problem := await self.hass.async_add_executor_job(look_over, self._folder()):
            raise Failed(f"not restarted: {problem}")
        await asyncio.sleep(SETTLE)
        await self.quiet(conf)
        self.data["restarting"] = version
        await self.store.async_save(self.data)
        self.publish("restarting", PENNY, version)
        # Home Assistant checks its settings first and doesn't restart when they are wrong.
        await self.hass.services.async_call("homeassistant", "restart", {}, blocking=True)
        return True

    async def _marketplace(self) -> None:
        entries = self.hass.config_entries.async_entries("marketplace")
        market = getattr(entries[0], "runtime_data", None) if entries else None
        repository = market.repositories.get_by_full_name(PENNY) if market else None
        if repository is None:
            raise Failed("the Marketplace doesn't know Penny's code")
        await repository.update_repository(ignore_issues=True, force=True)
        await repository.async_install_repository()

    async def after_start(self) -> None:
        """Did the restart bring the new version?"""
        version = self.data.get("restarting")
        if not version:
            return
        if number(self.running) >= number(version):
            await self._done(PENNY, self.running)
            self.hurry()  # the wall screen may be waiting for this one
        else:
            await self._failed(PENNY, version, f"version {self.running} is still running")

    # The wall screen

    def _supervisor(self) -> Any:
        from homeassistant.components.hassio.handler import get_supervisor_client  # noqa: PLC0415

        return get_supervisor_client(self.hass)

    async def _app(self) -> Any:
        for app in await self._supervisor().addons.list():
            if app.slug.endswith("_penny_beacon"):
                return app
        return None

    async def _have_beacon(self) -> str:
        app = await self._app()
        return str(app.version or "") if app else ""

    async def _install_beacon(self, version: str, conf: dict[str, Any]) -> bool:
        if not await self.image_ready(version):
            return False
        await self.quiet(conf)
        self.publish("installing", BEACON, version)
        from aiohasupervisor.models import StoreAddonUpdate  # noqa: PLC0415

        client = self._supervisor()
        await client.store.reload()
        slug = (await self._app()).slug
        await client.store.update_addon(slug, StoreAddonUpdate(backup=False, background=True))
        for _ in range(UPDATE_WAIT // 10):
            await asyncio.sleep(10)
            app = await self._app()
            if app and number(str(app.version)) >= number(version) and str(app.state) in ("started", "AddonState.STARTED"):
                break
        else:
            raise Failed("it didn't start again")
        await asyncio.sleep(15)
        if self.hass.services.has_service("browser_mod", "refresh"):
            await self.hass.services.async_call("browser_mod", "refresh", {"browser_id": [WALL]}, blocking=False)
        await self._done(BEACON, version)
        return True

    # ---------------------------------------------------------------- pull requests

    async def pulls(self, fresh: bool = False) -> list[dict[str, Any]]:
        at, rows = self.prs
        if at and not fresh and dt_util.utcnow() - at < PR_TTL:
            return rows
        token = (await self.config())["token"]
        rows = []
        for repo in APPS:
            for p in await self._github(f"repos/{repo}/pulls?state=open&base=main&per_page=20", token):
                if ((p.get("head") or {}).get("repo") or {}).get("full_name") != repo:
                    continue
                sha = p["head"]["sha"]
                full = await self._github(f"repos/{repo}/pulls/{p['number']}", token)
                runs = (await self._github(f"repos/{repo}/commits/{sha}/check-runs", token)).get("check_runs", [])
                text, pictures = tidy_body(p.get("body") or "")
                rows.append({
                    "repo": repo, "app": APPS[repo], "number": p["number"], "title": p.get("title") or "", "at": p.get("created_at") or "",
                    "url": p.get("html_url") or "", "sha": sha, "text": text, "pictures": pictures, "files": full.get("changed_files") or 0,
                    "fits": full.get("mergeable"), "checks": checks_state(runs)})
        rows.sort(key=lambda r: r["at"])
        self.prs = (dt_util.utcnow(), rows)
        return rows

    async def listing(self) -> dict[str, Any]:
        conf = await self.config()
        out: dict[str, Any] = {"can_merge": bool(conf["token"] and conf["pin"]), "auto": conf["auto"]}
        try:
            out["pulls"] = await self.pulls()
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, Refused) as err:
            out |= {"pulls": self.prs[1], "error": str(err) if isinstance(err, Refused) else "GitHub didn't answer."}
        return out

    async def _pin(self, given: str, right: str) -> None:
        now = dt_util.utcnow()
        until = dt_util.parse_datetime(self.data.get("locked_until") or "")
        if until and now < until:
            raise Refused(f"Too many wrong PINs. Try again in {int((until - now).total_seconds() // 60) + 1} minutes.")
        if hmac.compare_digest(given.encode(), right.encode()):
            if self.data.pop("wrong", None) or self.data.pop("locked_until", None):
                await self.store.async_save(self.data)
            return
        self.data["wrong"] = self.data.get("wrong", 0) + 1
        left = TRIES - self.data["wrong"]
        if left <= 0:
            self.data |= {"wrong": 0, "locked_until": (now + LOCK).isoformat()}
            self.hass.bus.async_fire(EVENT, {"status": "locked"})
        await self.store.async_save(self.data)
        raise Refused("That PIN isn't right." if left > 0 else "Too many wrong PINs. Try again in 15 minutes.")

    async def merge(self, repo: str, num: int, sha: str, pin: str) -> dict[str, Any]:
        async with self.merging:
            conf = await self.config()
            if not conf["token"] or not conf["pin"]:
                raise Refused("Merging from here isn't set up yet.")
            await self._pin(pin, conf["pin"])
            if repo not in APPS:
                raise Refused("That isn't one of Penny's.")
            pr = next((p for p in await self.pulls(fresh=True) if p["repo"] == repo and p["number"] == num), None)
            if pr is None:
                raise Refused("That change isn't open any more.")
            if pr["sha"] != sha:
                raise Refused("The change is not the one you looked at any more. Have another look.")
            if pr["checks"] == "failed":
                raise Refused("Its tests failed, so it can't be merged from here.")
            if pr["fits"] is False:
                raise Refused("It clashes with something newer. It needs a fix first.")
            raw = await self._github(f"repos/{repo}/pulls/{num}", conf["token"])
            if raw.get("draft"):
                said = await self._github("graphql", conf["token"], "POST", body={
                    "query": "mutation($id: ID!) { markPullRequestReadyForReview(input: {pullRequestId: $id}) { clientMutationId } }",
                    "variables": {"id": raw["node_id"]}})
                if said.get("errors"):
                    raise Refused("It is still marked as a draft on GitHub, and that couldn't be changed from here.")
            await self._github(f"repos/{repo}/pulls/{num}/merge", conf["token"], "PUT", body={"sha": sha, "merge_method": "merge"})
            self.prs = (None, [p for p in self.prs[1] if p is not pr])
            self.expect.add(repo)
            self.publish("building", repo)
            self.hurry()
            if changes := self.hass.data.get(f"{DOMAIN}_penny_changes"):
                self.hass.async_create_task(changes.poll())
            return {"merged": True}

    @callback
    def hurry(self, first: float = HURRY) -> None:
        """Look more often for a while: somebody is waiting for this one."""
        self.hurry_until = dt_util.utcnow() + HURRY_FOR

        async def again(_now: Any) -> None:
            self.cancel_hurry = None
            await self.check()
            if dt_util.utcnow() < self.hurry_until and self.state != "restarting":
                if self.expect or self.state in ("building", "waiting", "installing"):
                    self.cancel_hurry = async_call_later(self.hass, HURRY, again)
            else:
                self.expect.clear()  # from here on the ordinary looks are enough

        if self.cancel_hurry:
            self.cancel_hurry()
        self.cancel_hurry = async_call_later(self.hass, first, again)


@websocket_api.websocket_command({
    vol.Required("type"): COMMAND,
    vol.Required("action"): vol.In(("list", "merge", "hold", "latest", "install")),
    vol.Optional("repo"): str,
    vol.Optional("number"): int,
    vol.Optional("sha"): str,
    vol.Optional("pin"): vol.All(str, vol.Length(max=12)),
})
@websocket_api.async_response
async def ws_deploy(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The wall's side of it."""
    deploy: Deploy | None = hass.data.get(KEY)
    if deploy is None:
        connection.send_error(msg["id"], "not_ready", "Penny is still starting.")
        return
    if msg["action"] == "hold":
        deploy.held = True
        connection.send_result(msg["id"])
        return
    if msg["action"] == "list":
        connection.send_result(msg["id"], await deploy.listing())
        return
    if msg["action"] in ("latest", "install"):
        try:
            connection.send_result(msg["id"], await (deploy.latest() if msg["action"] == "latest" else deploy.install()))
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, Refused) as err:
            _LOGGER.warning("Penny deploy: could not look for updates: %s", type(err).__name__)
            connection.send_error(msg["id"], "unclear", str(err) if isinstance(err, Refused) else "GitHub didn't answer. Try again in a minute.")
        return
    try:
        connection.send_result(msg["id"], await deploy.merge(
            msg.get("repo", ""), msg.get("number", 0), msg.get("sha", ""), msg.get("pin", "")))
    except Refused as err:
        connection.send_error(msg["id"], "refused", str(err))
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError) as err:
        _LOGGER.warning("Penny deploy: merging got no clear answer: %s", type(err).__name__)
        connection.send_error(msg["id"], "unclear", "GitHub didn't answer clearly. Look again in a minute.")


async def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Start looking. Safe to call once per Home Assistant start."""
    if hass.data.get(KEY):
        return
    from homeassistant.loader import async_get_integration  # noqa: PLC0415

    deploy = Deploy(hass, str((await async_get_integration(hass, DOMAIN)).version or ""))
    hass.data[KEY] = deploy
    await deploy.load()
    await deploy.config()  # creates the file
    websocket_api.async_register_command(hass, ws_deploy)

    async def look(_now: Any = None) -> None:
        await deploy.check()

    async def started(_event: Any = None) -> None:
        await deploy.after_start()

    if hass.state is CoreState.running:
        hass.async_create_task(started())
    else:
        entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started))
    entry.async_on_unload(async_track_time_interval(hass, look, POLL))

    @callback
    def cleanup() -> None:
        if deploy.cancel_hurry:
            deploy.cancel_hurry()
        hass.data.pop(KEY, None)
        hass.states.async_remove(SENSOR)

    entry.async_on_unload(cleanup)
