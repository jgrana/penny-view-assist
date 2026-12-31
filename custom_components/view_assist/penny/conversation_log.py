"""Penny: keep a log of every conversation with Home Assistant's voice agents.

Why: so the family can see what Penny was asked and what she did, and so a weekly
review can find the bad moments (errors, "sorry, I couldn't", corrections, thumbs
down) and turn them into fixes.

- Every chat log event (question, answer, tool calls and results) is appended to
  /config/penny/conversations/YYYY-MM-DD.jsonl. Files older than RETENTION_DAYS are deleted.
- Feedback: the Home Assistant event `penny_feedback` ({rating: up|down, note?,
  conversation_id?}) is logged against that conversation, or the latest one. The wall's
  answer bubble has thumbs buttons that fire it; so does "Penny, that was wrong".
- Service `view_assist.penny_conversations` (returns a response): conversations from
  the last `days` days with flags for likely problems, and a summary.
"""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from datetime import timedelta
from pathlib import Path
from threading import Lock
from typing import Any

import voluptuous as vol

from homeassistant.core import Event, HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from .selftest import TESTING
from .silence import is_silence
from .voice import CURRENT as VOICE

_LOGGER = logging.getLogger(__name__)

FEEDBACK_EVENT = "penny_feedback"
SERVICE = "penny_conversations"
RETENTION_DAYS = 90
MAX_FIELD = 2000
LOCAL_AGENTS = ("conversation.home_assistant", "homeassistant")

APOLOGY = re.compile(
    r"\b(sorry|couldn'?t|could not|can'?t|cannot|unable to|not able to|i don'?t (know|have|see)|"
    r"no (device|entity|area) (called|named)|not sure|something went wrong|error)\b",
    re.I,
)
NONE_FAILED = re.compile(r"""['"]failed['"]\s*:\s*\[\s*\]""")
CORRECTION = re.compile(
    r"^(no|nope|stop|cancel|never ?mind|that'?s (wrong|not right|not what i (said|asked|meant))|"
    r"wrong|not that|i said|i meant)\b",
    re.I,
)


def _clip(value: Any, limit: int = MAX_FIELD) -> Any:
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _log_dir(hass: HomeAssistant) -> Path:
    return Path(hass.config.path("penny", "conversations"))


def _append(path: Path, line: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


def _prune(folder: Path, keep_days: int) -> None:
    if not folder.is_dir():
        return
    cutoff = (dt_util.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    for f in folder.glob("*.jsonl"):
        if f.stem < cutoff:
            f.unlink(missing_ok=True)


def _read(folder: Path, days: int) -> list[dict[str, Any]]:
    if not folder.is_dir():
        return []
    since = (dt_util.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    rows: list[dict[str, Any]] = []
    for f in sorted(folder.glob("*.jsonl")):
        if f.stem < since:
            continue
        for raw in f.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(raw))
            except ValueError:
                continue
    return rows


def summarize(rows: list[dict[str, Any]], problems_only: bool = False, limit: int = 200) -> dict[str, Any]:
    """Group log lines into conversations and flag the ones that probably went badly."""
    convs: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for r in rows:
        cid = r.get("cid") or "unknown"
        c = convs.get(cid)
        if c is None:
            c = {"id": cid, "started": r.get("ts"), "agent": None, "turns": [], "feedback": [], "flags": []}
            convs[cid] = c
            order.append(cid)
        role = r.get("role")
        if role == "feedback":
            c["feedback"].append({"rating": r.get("rating"), "note": r.get("note"), "ts": r.get("ts")})
            continue
        if role in ("user", "assistant", "tool_result"):
            turn = {"role": role, "ts": r.get("ts")}
            if r.get("text"):
                turn["text"] = r["text"]
            if r.get("speaker"):
                turn["speaker"] = r["speaker"]
            if r.get("tool_calls"):
                turn["tools"] = r["tool_calls"]
            if role == "tool_result":
                turn["tool"] = r.get("tool_name")
                turn["result"] = r.get("result")
            c["turns"].append(turn)
            if r.get("agent") and role == "assistant":
                c["agent"] = r["agent"]

    last_question: tuple[str, Any] | None = None
    for cid in order:
        c = convs[cid]
        users = [t for t in c["turns"] if t["role"] == "user"]
        answers = [t for t in c["turns"] if t["role"] == "assistant" and t.get("text")]
        flags = c["flags"]
        if users and not answers:
            flags.append("no_answer")
        # She decided it wasn't meant for her. Worth a look: was it?
        if any(is_silence(t["text"]) for t in answers):
            flags.append("stayed_silent")
        if any(APOLOGY.search(t.get("text", "")) for t in answers):
            flags.append("apology_or_error")
        # Home Assistant ends every good answer with an empty list of what failed.
        if any(re.search(r"\b(error|exception|failed|not found|invalid)\b", NONE_FAILED.sub("", str(t.get("result", ""))), re.I)
               for t in c["turns"] if t["role"] == "tool_result"):
            flags.append("tool_error")
        if any(CORRECTION.search(t.get("text", "").strip()) for t in users[1:]):
            flags.append("user_corrected")
        if any(f.get("rating") == "down" for f in c["feedback"]):
            flags.append("thumbs_down")
        if c["agent"] in LOCAL_AGENTS and any(APOLOGY.search(t.get("text", "")) for t in answers):
            flags.append("not_understood")
        # Same question again within two minutes of the last conversation: the first try failed.
        if users:
            q = users[0].get("text", "").strip().lower()
            ts = dt_util.parse_datetime(str(c["started"] or ""))
            if last_question and q and q == last_question[0] and ts and last_question[1] \
                    and (ts - last_question[1]).total_seconds() < 120:
                flags.append("asked_again")
            last_question = (q, ts)
        if users and answers:
            t0 = dt_util.parse_datetime(str(users[0]["ts"]))
            t1 = dt_util.parse_datetime(str(answers[-1]["ts"]))
            if t0 and t1 and (t1 - t0).total_seconds() > 12:
                flags.append("slow")

    items = [convs[c] for c in order]
    flagged = [c for c in items if c["flags"]]
    counts: dict[str, int] = {}
    for c in flagged:
        for f in c["flags"]:
            counts[f] = counts.get(f, 0) + 1
    shown = flagged if problems_only else items
    return {
        "summary": {
            "conversations": len(items),
            "with_problems": len(flagged),
            "thumbs_up": sum(1 for c in items for f in c["feedback"] if f.get("rating") == "up"),
            "thumbs_down": sum(1 for c in items for f in c["feedback"] if f.get("rating") == "down"),
            "flags": counts,
        },
        "conversations": shown[-limit:],
    }


@callback
def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Start logging conversations. Safe to call once per Home Assistant start."""
    if hass.data.get(f"{DOMAIN}_penny_conv_log"):
        return
    hass.data[f"{DOMAIN}_penny_conv_log"] = True
    folder = _log_dir(hass)
    latest = {"cid": None}
    # Recent conversations, newest last: (conversation_id, last thing the person said). Voice
    # feedback ("that was wrong") is a conversation of its own, so it is credited to the newest
    # conversation that is not the feedback itself.
    recent: list[tuple[str, str]] = []

    # Written one after the other: two jobs at the same time could swap a question and its answer.
    pending: deque[tuple[Path, dict[str, Any]]] = deque()
    one_at_a_time = Lock()

    def drain() -> None:
        with one_at_a_time:
            while pending:
                _append(*pending.popleft())

    def write(line: dict[str, Any]) -> None:
        line.setdefault("ts", dt_util.now().isoformat(timespec="seconds"))
        path = folder / f"{dt_util.now().strftime('%Y-%m-%d')}.jsonl"
        pending.append((path, line))
        hass.async_add_executor_job(drain)

    try:
        from homeassistant.components.conversation.chat_log import (  # noqa: PLC0415
            async_subscribe_chat_logs,
        )
        from homeassistant.components.conversation.const import (  # noqa: PLC0415
            ChatLogEventType,
        )
    except ImportError:
        _LOGGER.warning("Penny conversation log: this Home Assistant has no chat log subscriptions")
        return

    @callback
    def on_chat_log(conversation_id: str, event_type: Any, data: dict[str, Any]) -> None:
        if TESTING.get():
            return  # Penny testing herself (penny/selftest.py)
        if event_type == ChatLogEventType.CREATED:
            latest["cid"] = conversation_id
            # The first question comes with the new chat log, not as an event of its own.
            for first in (data.get("chat_log") or {}).get("content") or []:
                if first.get("role") == "user":
                    on_content(conversation_id, first)
            return
        if event_type == ChatLogEventType.CONTENT_ADDED:
            on_content(conversation_id, data.get("content") or {})

    @callback
    def on_content(conversation_id: str, content: dict[str, Any]) -> None:
        role = content.get("role")
        if role == "system":
            return
        latest["cid"] = conversation_id
        if role == "user" and content.get("content"):
            said = str(content["content"]).strip().lower()
            recent[:] = [r for r in recent if r[0] != conversation_id][-19:] + [(conversation_id, said)]
        line: dict[str, Any] = {"cid": conversation_id, "role": role, "agent": content.get("agent_id")}
        if content.get("content"):
            line["text"] = _clip(content["content"])
        if role == "user" and (run := VOICE.get()):
            line["speaker"] = run.person.id if run.person else "unknown"
        if content.get("tool_calls"):
            line["tool_calls"] = [
                {"name": getattr(t, "tool_name", None) or (t.get("tool_name") if isinstance(t, dict) else None),
                 "args": _clip(getattr(t, "tool_args", None) or (t.get("tool_args") if isinstance(t, dict) else None), 500)}
                for t in content["tool_calls"]
            ]
        if role == "tool_result":
            line["tool_name"] = content.get("tool_name")
            line["result"] = _clip(content.get("tool_result"), 1500)
        write(line)

    entry.async_on_unload(async_subscribe_chat_logs(hass, on_chat_log))

    @callback
    def on_feedback(event: Event) -> None:
        d = event.data or {}
        rating = str(d.get("rating") or "down").lower()
        cid = d.get("conversation_id")
        if not cid:
            note = str(d.get("note") or "").strip().lower()
            cid = next((c for c, said in reversed(recent) if not note or said != note), latest["cid"])
        write({
            "cid": cid,
            "role": "feedback",
            "rating": "up" if rating in ("up", "good", "1", "true") else "down",
            "note": _clip(d.get("note"), 500),
        })

    entry.async_on_unload(hass.bus.async_listen(FEEDBACK_EVENT, on_feedback))

    async def prune(_now: Any = None) -> None:
        await hass.async_add_executor_job(_prune, folder, RETENTION_DAYS)

    entry.async_on_unload(async_track_time_interval(hass, prune, timedelta(hours=12)))
    hass.async_create_task(prune())

    async def handle_service(call: ServiceCall) -> dict[str, Any]:
        days = int(call.data.get("days", 7))
        rows = await hass.async_add_executor_job(_read, folder, days)
        return summarize(rows, bool(call.data.get("problems_only", False)), int(call.data.get("limit", 200)))

    if not hass.services.has_service(DOMAIN, SERVICE):
        hass.services.async_register(
            DOMAIN,
            SERVICE,
            handle_service,
            schema=vol.Schema({
                vol.Optional("days", default=7): vol.All(vol.Coerce(int), vol.Range(min=1, max=RETENTION_DAYS)),
                vol.Optional("problems_only", default=False): cv.boolean,
                vol.Optional("limit", default=200): vol.All(vol.Coerce(int), vol.Range(min=1, max=1000)),
            }),
            supports_response=SupportsResponse.ONLY,
        )

    @callback
    def cleanup() -> None:
        hass.data.pop(f"{DOMAIN}_penny_conv_log", None)
        hass.services.async_remove(DOMAIN, SERVICE)

    entry.async_on_unload(cleanup)
    _LOGGER.debug("Penny conversation log: writing to %s", folder)
