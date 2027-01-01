"""Penny: "make the clock bigger" by voice becomes a pull request John can approve.

Penny's everyday voice model never touches code. It hands the request to a saved Claude Code
cloud task (a stronger model with access to the Penny repos), which works on a branch and
opens a pull request. Nothing reaches the wall until John merges it, on GitHub or on the wall with
his PIN; then it installs itself (deploy.py).

Service `view_assist.penny_change` (returns a response):
    action: draft  -> request: what to change. Saves a draft and returns its id. Sends nothing.
    action: send   -> id: the draft. Starts the cloud task. Refused unless the person has said
                      something new since the draft, so Penny has to read it back and hear a yes.
    action: status -> the latest requests and where they stand.
    action: log    -> for the wall's What's new screen: every request, plus the changelog read from
                      GitHub (John's commits on the public Penny repositories, kept for 10 minutes).

draft and send only work from a conversation with Penny (voice or typed), because the check
reads that conversation. The Claude app's Home Assistant connector can only ask for status.

Progress comes from GitHub's public API: the task writes "Penny-Request: <id>" in the pull
request, and while a request is open we look for it every few minutes. Every step fires the
event `penny_change` (status started | ready | merged | closed | no_pr); the automation in
penny-ai ha/penny_changes.yaml turns those into notifications.

`sensor.penny_changes`: state = requests still open; attribute `open` lists them for the dashboard.

The task's address and token live in /config/view_assist/penny_changes.yaml (created empty on
first start, typed in by John, read on every send, never logged).
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any

import aiohttp
import voluptuous as vol
import yaml

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from .deploy import tidy_body

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_change"
EVENT = "penny_change"
CONFIG_FILE = "view_assist/penny_changes.yaml"
DEFAULT_CONFIG = """\
# Penny change requests (penny-view-assist penny/changes.py).
# From claude.ai/code/routines: open the task "Penny changes", add an API trigger and
# generate a token, then paste both values between the quotes. The token is shown once.
# Used on the next request; no restart needed. Never copy this file into a repository.
url: ""
token: ""
"""
# The token is only ever sent to an address that looks like this.
FIRE_URL = re.compile(r"^https://api\.anthropic\.com/v1/claude_code/routines/[A-Za-z0-9_-]+/fire$")
API_VERSION = "2026-10-21"
REPOS = ("jgrana/penny-beacon", "jgrana/penny-view-assist")  # public, so no GitHub key is needed

POLL = timedelta(minutes=5)
DRAFT_TTL = timedelta(minutes=10)
WAIT_FOR_PR = timedelta(hours=24)  # then say that no pull request turned up
WAIT_FOR_MERGE = timedelta(days=14)
PER_DAY = 50  # nobody asks this often; it only stops a runaway (John, 2027-01-01: no daily limit)
KEEP = 200
SENSOR = "sensor.penny_changes"
# What's new: the public repositories, with the name the family sees.
LOG_REPOS = {
    "jgrana/penny-beacon": "Wall screen",
    "jgrana/penny-view-assist": "Penny",
    "jgrana/penny-kiosk": "Screen and voice apps",
    "jgrana/penny-intercom": "Front door",
}
LOG_AUTHOR = "jonathan.grana@gmail.com"  # leaves out the original projects' own commits
LOG_TTL = timedelta(minutes=10)
MAX_REQUEST = 2000
NO = re.compile(r"^\s*(no|nope|nah|don'?t|do not|stop|cancel|never ?mind|wait|forget it)\b", re.I)


def load_config(path: Path) -> dict[str, str]:
    """Read the task's address and token; create the empty file the first time."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
        path.chmod(0o600)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        # The parser's message can quote the line with the token, so it is not logged.
        _LOGGER.error("Penny changes: %s is not valid YAML", CONFIG_FILE)
        data = None
    data = data if isinstance(data, dict) else {}
    return {k: str(data.get(k) or "").strip() for k in ("url", "token")}


def user_turns(log: Any) -> tuple[int, str]:
    """How many times the person has spoken in this conversation, and the last thing they said."""
    said = [c for c in getattr(log, "content", []) if getattr(c, "role", None) == "user"]
    return len(said), str(said[-1].content or "") if said else ""


def confirm_problem(draft: dict[str, Any], conversation_id: str, turns: int, last: str) -> str | None:
    """Why this draft may not be sent yet; None when the person has answered."""
    if conversation_id == draft["conversation_id"] and turns <= draft["turns"]:
        return "Not sent. Read the request back, ask if it is right, and wait for the answer."
    if NO.search(last):
        return "Not sent. The person did not say yes."
    return None


def pr_for(request_id: str, repo: str, pulls: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The pull request made for this request. Ones from other people's forks don't count."""
    mark = re.compile(rf"^\W*Penny-Request:\W*{re.escape(request_id)}\W*$", re.M)
    for pr in pulls:
        head = ((pr.get("head") or {}).get("repo") or {}).get("full_name")
        if head == repo and mark.search(pr.get("body") or ""):
            return pr
    return None


def pr_state(pr: dict[str, Any]) -> str:
    if pr.get("merged_at"):
        return "merged"
    return "closed" if pr.get("state") == "closed" else "ready"


def tidy_title(message: str) -> tuple[str, str]:
    """(version, words) from a commit's first line: "Penny 1.74.0-penny.31: the ..." -> ("penny.31", "The ...")."""
    line = (message or "").strip().split("\n")[0].strip()
    found = re.search(r"\bpenny\.\d+", line)
    line = re.sub(r"^Penny [\d.]+-penny\.\d+:\s*", "", line)
    line = re.sub(r"\s*\([\d.]+-penny\.\d+\)$", "", line)
    line = re.sub(r"^(?:fix|feat|chore|docs|refactor)(?:\([^)]*\))?!?:\s*", "", line)
    return (found[0] if found else ""), line[:1].upper() + line[1:]


def log_rows(repo: str, commits: list[dict[str, Any]]) -> list[dict[str, str]]:
    rows = []
    for c in commits:
        if len(c.get("parents") or []) > 1:
            continue  # merges say nothing new
        version, title = tidy_title((c.get("commit") or {}).get("message") or "")
        rows.append({"repo": repo, "app": LOG_REPOS[repo], "version": version, "title": title,
                     "at": ((c.get("commit") or {}).get("author") or {}).get("date") or "",
                     "sha": str(c.get("sha") or "")[:7], "url": c.get("html_url") or ""})
    return rows


def _age(when: str) -> timedelta:
    parsed = dt_util.parse_datetime(when)
    return dt_util.utcnow() - parsed if parsed else timedelta(days=999)


class Changes:
    """Drafts, sent requests and their pull requests."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store = Store(hass, 1, f"{DOMAIN}.penny_changes", private=True)
        self.requests: list[dict[str, Any]] = []
        self.drafts: dict[str, dict[str, Any]] = {}
        self.log_cache: dict[str, tuple[str, list[dict[str, str]]]] = {}

    async def load(self) -> None:
        self.requests = (await self.store.async_load() or {}).get("requests", [])
        self.publish()

    async def save(self) -> None:
        self.requests = self.requests[-KEEP:]
        await self.store.async_save({"requests": self.requests})
        self.publish()

    @callback
    def publish(self) -> None:
        open_ = [r for r in self.requests if r["status"] in ("started", "ready")]
        self.hass.states.async_set(SENSOR, str(len(open_)), {
            "friendly_name": "Penny: change requests", "icon": "mdi:pencil-ruler-outline",
            "open": [{"id": r["id"], "request": r["request"][:120], "status": r["status"], "at": r["at"]} for r in open_],
        })

    def _fire(self, req: dict[str, Any], status: str, **extra: Any) -> None:
        self.hass.bus.async_fire(EVENT, {"status": status, "id": req["id"], "request": req["request"],
                                         "session": req.get("session", ""), **extra})

    async def _config(self) -> dict[str, str]:
        return await self.hass.async_add_executor_job(load_config, Path(self.hass.config.path(CONFIG_FILE)))

    async def draft(self, text: str, log: Any) -> dict[str, Any]:
        text = text.strip()
        if not text:
            return {"error": "Say what to change."}
        if len(text) > MAX_REQUEST:
            return {"error": f"Too long: keep it under {MAX_REQUEST} characters."}
        conf = await self._config()
        if not FIRE_URL.match(conf["url"]) or not conf["token"]:
            return {"error": "Change requests are not set up yet. John needs to finish the setup."}
        turns, _ = user_turns(log)
        self.drafts = {k: d for k, d in self.drafts.items() if _age(d["at"]) < DRAFT_TTL}
        request_id = f"pc-{secrets.token_hex(4)}"
        self.drafts[request_id] = {"request": text, "conversation_id": log.conversation_id,
                                   "turns": turns, "at": dt_util.utcnow().isoformat()}
        return {"id": request_id, "request": text, "sent": False,
                "next": "Read the request back in one sentence and ask if it is right. Send it only after a yes."}

    async def send(self, request_id: str, log: Any) -> dict[str, Any]:
        draft = self.drafts.get(request_id)
        if not draft or _age(draft["at"]) >= DRAFT_TTL:
            return {"sent": False, "error": "That draft is gone. Make a new one."}
        turns, last = user_turns(log)
        if problem := confirm_problem(draft, log.conversation_id, turns, last):
            return {"sent": False, "error": problem}
        if sum(_age(r["at"]) < timedelta(days=1) for r in self.requests) >= PER_DAY:
            return {"sent": False, "error": f"That is already {PER_DAY} change requests in a day. Something may be going wrong: John should have a look."}
        conf = await self._config()
        if not FIRE_URL.match(conf["url"]) or not conf["token"]:
            return {"sent": False, "error": "Change requests are not set up yet."}

        # The endpoint has no duplicate check, so a draft is used up before the call and never retried.
        self.drafts.pop(request_id, None)
        req = {"id": request_id, "request": draft["request"], "at": dt_util.utcnow().isoformat(),
               "status": "started", "session": "", "prs": {}}
        self.requests.append(req)
        await self.save()
        try:
            async with async_get_clientsession(self.hass).post(
                conf["url"],
                json={"text": f"Request id: {request_id}\nRequest: {draft['request']}"},
                headers={"Authorization": f"Bearer {conf['token']}", "anthropic-version": API_VERSION},
                timeout=aiohttp.ClientTimeout(total=30),
                allow_redirects=False,
            ) as resp:
                status = resp.status
                body = await resp.json(content_type=None) if status == 200 else {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Penny changes: no clear answer from the cloud task: %s", type(err).__name__)
            return {"sent": "unknown", "id": request_id,
                    "error": "No clear answer, so it may or may not have started. Do not send it again; John can check."}
        if status != 200:
            _LOGGER.warning("Penny changes: the cloud task refused the request (HTTP %s)", status)
            self.requests.remove(req)
            await self.save()
            why = {400: "the task is paused", 401: "the token is wrong", 403: "the account has no access",
                   404: "the task was not found", 429: "the hourly limit is reached"}.get(status, "the service had an error")
            return {"sent": False, "error": f"It did not start: {why}. John can fix it."}
        link = str((body or {}).get("claude_code_session_url") or "")
        req["session"] = link if link.startswith("https://claude.ai/") else ""
        await self.save()
        self._fire(req, "started")
        return {"sent": True, "id": request_id,
                "next": "Say the change is being worked on and John will get a message when it is ready to approve."}

    def status(self) -> dict[str, Any]:
        return {"requests": [{"request": r["request"], "asked": r["at"], "status": r["status"],
                              "pull_requests": [p["title"] for p in r["prs"].values()]}
                             for r in reversed(self.requests[-5:])]}

    async def _github(self, path: str) -> Any:
        async with async_get_clientsession(self.hass).get(
            f"https://api.github.com/repos/{path}",
            headers={"Accept": "application/vnd.github+json"},
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            resp.raise_for_status()
            return await resp.json()

    async def log(self) -> dict[str, Any]:
        """Every request, and what changed lately according to GitHub."""
        rows: list[dict[str, str]] = []
        missing = []
        for repo in LOG_REPOS:
            when, cached = self.log_cache.get(repo, ("", []))
            if not when or _age(when) >= LOG_TTL:
                try:
                    cached = log_rows(repo, await self._github(f"{repo}/commits?author={LOG_AUTHOR}&per_page=60"))
                    self.log_cache[repo] = (dt_util.utcnow().isoformat(), cached)
                except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                    _LOGGER.debug("Penny changes: no changelog from %s: %s", repo, err)
                    missing.append(LOG_REPOS[repo])  # show the last one we had
            rows += cached
        rows.sort(key=lambda r: r["at"], reverse=True)
        return {"changes": rows[:120], "missing": missing, "requests": [
            {"id": r["id"], "request": r["request"], "at": r["at"], "status": r["status"],
             "pull_requests": list(r["prs"].values())} for r in reversed(self.requests)]}

    async def poll(self) -> None:
        """Look for new pull requests and for ones that were merged or closed."""
        open_ = [r for r in self.requests if r["status"] in ("started", "ready")]
        if not open_:
            return
        changed = False
        read_all = True
        for repo in REPOS:
            try:
                pulls = await self._github(f"{repo}/pulls?state=all&sort=created&direction=desc&per_page=50")
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                _LOGGER.debug("Penny changes: could not read %s: %s", repo, err)
                read_all = False
                continue
            for req in open_:
                pr = pr_for(req["id"], repo, pulls)
                if not pr:
                    continue
                state, before = pr_state(pr), (req["prs"].get(repo) or {}).get("state")
                if state == before:
                    continue
                req["prs"][repo] = {"state": state, "title": pr.get("title") or "", "url": pr.get("html_url") or ""}
                changed = True
                pictures = tidy_body(pr.get("body") or "")[1] if state == "ready" else []
                self._fire(req, state, repo=repo, title=pr.get("title") or "", url=pr.get("html_url") or "",
                           image=pictures[0]["url"] if pictures else "")
        for req in open_:
            states = {p["state"] for p in req["prs"].values()}
            now = req["status"]
            if not states:
                # Don't give up on a request while GitHub is unreachable.
                if read_all and _age(req["at"]) > WAIT_FOR_PR:
                    now = "no_pr"
                    self._fire(req, "no_pr")
            elif "ready" in states:
                now = "ready" if _age(req["at"]) < WAIT_FOR_MERGE else "not_merged"
            else:
                now = "merged" if "merged" in states else "closed"
            if now != req["status"]:
                req["status"] = now
                changed = True
        if changed:
            await self.save()


async def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Set up change requests. Safe to call once per Home Assistant start."""
    key = f"{DOMAIN}_penny_changes"
    if hass.data.get(key):
        return
    changes = Changes(hass)
    hass.data[key] = changes
    await changes.load()
    await hass.async_add_executor_job(load_config, Path(hass.config.path(CONFIG_FILE)))

    async def poll(_now: Any = None) -> None:
        await changes.poll()

    entry.async_on_unload(async_track_time_interval(hass, poll, POLL))

    async def handle(call: ServiceCall) -> dict[str, Any]:
        action = call.data["action"]
        if action == "status":
            return changes.status()
        if action == "log":
            return await changes.log()
        from homeassistant.components.conversation.chat_log import current_chat_log  # noqa: PLC0415

        log = current_chat_log.get()
        if log is None:
            return {"sent": False, "error": "Change requests only work while talking to Penny."}
        if action == "draft":
            return await changes.draft(call.data.get("request", ""), log)
        return await changes.send(call.data.get("id", "").strip(), log)

    hass.services.async_register(
        DOMAIN,
        SERVICE,
        handle,
        schema=vol.Schema({
            vol.Required("action"): vol.In(("draft", "send", "status", "log")),
            vol.Optional("request"): cv.string,
            vol.Optional("id"): cv.string,
        }),
        supports_response=SupportsResponse.ONLY,
    )

    @callback
    def cleanup() -> None:
        hass.data.pop(key, None)
        hass.services.async_remove(DOMAIN, SERVICE)
        hass.states.async_remove(SENSOR)

    entry.async_on_unload(cleanup)
