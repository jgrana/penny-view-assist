"""Penny: "ask my assistant to email the plumber" is passed on to the owner's own Claude assistant.

Penny has no mail and none of the owner's other connections, and gets none here. She hands the words to a saved
Claude Code cloud task of the owner's, which has them. Three things must happen first, all checked by this code and
not by the model:

1. The voice asking is recognized as the owner's (voice.py). Unknown voices, other people and typed requests are refused.
2. The person has answered Penny's read-back, and not with a no.
3. The owner taps Approve on the phone, where the exact words are shown.

The third is the lock. A recording can fool voice recognition, so a voice alone must never send anything.

Service `view_assist.penny_assistant` (returns a response), only while talking to Penny:
    action: draft -> request: what to pass on. Saves a draft and returns its id. Sends nothing.
    action: send  -> id: the draft. Asks for approval on the phone; the tap there starts the cloud task.

Drafts and requests waiting for a tap are only kept in memory: a restart or 15 minutes drops them.

The task's address and token, whose voice it is and which phone to ask are in
/config/view_assist/penny_assistant.yaml (created empty on first start, read on every use, never logged).
"""

from __future__ import annotations

import logging
import re
import secrets
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import voluptuous as vol
import yaml

from homeassistant.core import Event, HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from .changes import API_VERSION, FIRE_URL, confirm_problem, user_turns
from .voice import CURRENT

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_assistant"
CONFIG_FILE = "view_assist/penny_assistant.yaml"
DEFAULT_CONFIG = """\
# Penny passes requests on to your own Claude assistant (penny-view-assist penny/assistant.py).
# url and token: from claude.ai/code/routines, the API trigger of the task that should do the work.
# owner: whose voice may ask, an id from penny_voice.yaml.
# phone: that person's own phone, which has to approve every request, like notify.mobile_app_my_phone.
# Off until all four are filled in. No restart needed. Never copy this file into a repository.
url: ""
token: ""
owner: ""
phone: ""
"""
PHONE = re.compile(r"^notify\.(mobile_app_\w+)$")
PHONE_EVENT = "mobile_app_notification_action"  # what the Home Assistant app sends when a button is tapped
APPROVE, DECLINE = "PENNY_ASSISTANT_YES_", "PENNY_ASSISTANT_NO_"

TTL = timedelta(minutes=15)
PER_DAY = 10
MAX_REQUEST = 500  # so the phone can show all of what is being approved
NOT_SET_UP = "Passing requests on is not set up yet."


def load_config(path: Path) -> dict[str, str] | None:
    """The settings, or None until they are complete; creates the empty file the first time."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
        path.chmod(0o600)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        # The parser's message can quote the line with the token, so it is not logged.
        _LOGGER.error("Penny assistant: %s is not valid YAML", CONFIG_FILE)
        data = None
    data = data if isinstance(data, dict) else {}
    conf = {k: str(data.get(k) or "").strip() for k in ("url", "token", "owner", "phone")}
    if not all(conf.values()) or not FIRE_URL.match(conf["url"]) or not PHONE.match(conf["phone"]):
        return None
    return conf


def voice_problem(owner: str, *, answer: bool = False) -> str | None:
    """Why the voice of this request may not ask; None when it is the owner's.

    `answer`: a "yes" is often too short to be sure of, which is fine after a request that was recognized
    (same rule as line_for in voice.py).
    """
    run = CURRENT.get()
    if run is None:
        return "Not passed on. This only works by voice."
    if run.sample is None and run.person is not None and run.person.id == owner:
        return None
    if answer and run.available and run.person is None and (run.reason == "too short" or run.best == owner):
        return None
    return "Not passed on. The voice was not recognized as the one person who may use this."


class Assistant:
    """Drafts, and requests waiting for a tap on the phone."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.drafts: dict[str, dict[str, Any]] = {}
        self.waiting: dict[str, dict[str, Any]] = {}  # by the secret part of the button's name
        self.asked: deque[datetime] = deque(maxlen=PER_DAY)

    async def config(self) -> dict[str, str] | None:
        return await self.hass.async_add_executor_job(load_config, Path(self.hass.config.path(CONFIG_FILE)))

    def _tidy(self) -> None:
        now = dt_util.utcnow()
        self.drafts = {k: d for k, d in self.drafts.items() if now - d["at"] < TTL}
        self.waiting = {k: d for k, d in self.waiting.items() if now - d["at"] < TTL}

    async def _tell(self, phone: str, message: str, data: dict[str, Any] | None = None) -> bool:
        try:
            await self.hass.services.async_call(
                "notify", phone.removeprefix("notify."),
                {"title": "Penny: for your assistant", "message": message, "data": data or {}}, blocking=True)
        except (HomeAssistantError, vol.Invalid) as err:
            _LOGGER.warning("Penny assistant: the phone could not be reached: %s", type(err).__name__)
            return False
        return True

    async def draft(self, text: str, log: Any) -> dict[str, Any]:
        text = text.strip()
        if not (conf := await self.config()):
            return {"error": NOT_SET_UP}
        if problem := voice_problem(conf["owner"]):
            return {"error": problem}
        if not text:
            return {"error": "Say what to pass on."}
        if len(text) > MAX_REQUEST:
            return {"error": f"Too long: keep it under {MAX_REQUEST} characters."}
        self._tidy()
        draft_id = f"pa-{secrets.token_hex(4)}"
        self.drafts[draft_id] = {"request": text, "conversation_id": log.conversation_id,
                                 "turns": user_turns(log)[0], "at": dt_util.utcnow()}
        return {"id": draft_id, "request": text, "sent": False,
                "next": "Read the request back in one sentence and ask if it is right. Send it only after a yes."}

    async def send(self, draft_id: str, log: Any) -> dict[str, Any]:
        if not (conf := await self.config()):
            return {"sent": False, "error": NOT_SET_UP}
        if problem := voice_problem(conf["owner"], answer=True):
            return {"sent": False, "error": problem}
        self._tidy()
        draft = self.drafts.get(draft_id)
        # Only in the conversation it was made in: that is where the owner's voice was heard.
        if not draft or draft["conversation_id"] != log.conversation_id:
            return {"sent": False, "error": "That draft is gone. Make a new one."}
        if problem := confirm_problem(draft, log.conversation_id, *user_turns(log)):
            return {"sent": False, "error": problem}
        now = dt_util.utcnow()
        if len(self.asked) == PER_DAY and now - self.asked[0] < timedelta(days=1):
            return {"sent": False, "error": f"That is already {PER_DAY} requests in a day. Try again tomorrow."}
        del self.drafts[draft_id]
        self.asked.append(now)
        key = secrets.token_hex(16)  # only the phone is told, so nothing else can approve
        self.waiting[key] = {"id": draft_id, "request": draft["request"], "at": now}
        if not await self._tell(conf["phone"], draft["request"], {
            "tag": draft_id,
            "actions": [
                {"action": f"{APPROVE}{key}", "title": "Approve", "authenticationRequired": True},
                {"action": f"{DECLINE}{key}", "title": "Don't send", "destructive": True},
            ],
        }):
            self.waiting.pop(key, None)
            return {"sent": False, "error": "The phone could not be asked, so nothing was passed on."}
        return {"sent": False, "waiting_for_approval": True,
                "next": "Say it is waiting for approval on the phone. Don't say it was sent or done."}

    async def tapped(self, action: str) -> None:
        """A button on the phone. The request leaves the list before anything is sent, so it is never sent twice."""
        self._tidy()
        item = self.waiting.pop(action.removeprefix(APPROVE).removeprefix(DECLINE), None)
        if not action.startswith(APPROVE):
            return
        if not (conf := await self.config()):
            _LOGGER.warning("Penny assistant: approved, but %s is not complete any more", CONFIG_FILE)
            return
        if not item:
            await self._tell(conf["phone"], "That request was no longer waiting, so nothing was sent. Ask Penny again.")
            return
        message, link = await self._fire(conf, item)
        await self._tell(conf["phone"], message, {"tag": item["id"], **({"url": link, "clickAction": link} if link else {})})

    async def _fire(self, conf: dict[str, str], item: dict[str, Any]) -> tuple[str, str]:
        """Start the cloud task: (what to tell the owner, link to the session)."""
        try:
            async with async_get_clientsession(self.hass).post(
                conf["url"],
                json={"text": f"Request id: {item['id']}\nRequest: {item['request']}"},
                headers={"Authorization": f"Bearer {conf['token']}", "anthropic-version": API_VERSION},
                timeout=aiohttp.ClientTimeout(total=30),
                allow_redirects=False,
            ) as resp:
                status = resp.status
                body = await resp.json(content_type=None) if status == 200 else {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Penny assistant: no clear answer from the cloud task: %s", type(err).__name__)
            return "No clear answer, so your assistant may or may not have started. Check before asking again.", ""
        if status != 200:
            _LOGGER.warning("Penny assistant: the cloud task refused the request (HTTP %s)", status)
            return f"Your assistant did not start (error {status}).", ""
        link = str((body if isinstance(body, dict) else {}).get("claude_code_session_url") or "")
        return "Your assistant is working on it. Tap to follow along.", link if link.startswith("https://claude.ai/") else ""


async def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Set up the service and listen for the phone's buttons."""
    assistant = Assistant(hass)
    await assistant.config()  # creates the empty file

    async def handle(call: ServiceCall) -> dict[str, Any]:
        from homeassistant.components.conversation.chat_log import current_chat_log  # noqa: PLC0415

        log = current_chat_log.get()
        if log is None:
            return {"sent": False, "error": "This only works while talking to Penny."}
        if call.data["action"] == "draft":
            return await assistant.draft(call.data.get("request", ""), log)
        return await assistant.send(call.data.get("id", "").strip(), log)

    async def on_tap(event: Event) -> None:
        action = str(event.data.get("action") or "")
        if action.startswith((APPROVE, DECLINE)):
            await assistant.tapped(action)

    hass.services.async_register(
        DOMAIN,
        SERVICE,
        handle,
        schema=vol.Schema({
            vol.Required("action"): vol.In(("draft", "send")),
            vol.Optional("request"): cv.string,
            vol.Optional("id"): cv.string,
        }),
        supports_response=SupportsResponse.ONLY,
    )
    entry.async_on_unload(hass.bus.async_listen(PHONE_EVENT, on_tap))

    @callback
    def cleanup() -> None:
        hass.services.async_remove(DOMAIN, SERVICE)

    entry.async_on_unload(cleanup)
