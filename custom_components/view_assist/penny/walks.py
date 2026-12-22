"""Penny: the dog walker's schedule from Sniffr (app.sniffrpack.com) as a calendar.

Sniffr has no calendar feed for customers, so this signs in as the customer and reads the same four lists as its
Schedule page: the weekly windows, the one-off requests, the walks made from them, and which of those still need
confirming. It only reads (GET, after the sign-in) and changes nothing there.

The sign-in is in /config/view_assist/penny_sniffr.yaml, typed in by its owner. After a refused sign-in nothing is
tried again until that file changes, so a wrong password can't lock the account.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp
import yaml

_LOGGER = logging.getLogger(__name__)

API = "https://api.sniffrpack.com"
CONFIG_FILE = "view_assist/penny_sniffr.yaml"
DEFAULT_CONFIG = """\
# Dog walks from Sniffr (app.sniffrpack.com) on the wall calendar.
# Type your Sniffr email and password between the quotes and save. It is picked up within a few minutes.
email: ""
password: ""
# If the password has a " or a \\ in it, put single quotes around it instead.
# Only needed with more than one dog: the dog's name in Sniffr.
dog: ""
"""
DAYS_AHEAD, DAYS_BACK = 42, 21
OVER = {"banked", "canceled", "completed"}


class SniffrError(Exception):
    """Sniffr didn't answer as expected; try again later."""


class SniffrRefused(SniffrError):
    """Wrong email or password."""


@dataclass(frozen=True)
class Walk:
    """One walk, as the calendar shows it."""

    uid: str
    date: dt.date
    start: dt.time
    end: dt.time
    minutes: int | None
    walker: str | None
    weekly: bool
    state: str  # booked | unconfirmed | done


def load_config(path: Path) -> dict[str, str]:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        data = None  # never pass the error on: its text quotes the line, which can be the password
    if not isinstance(data, dict):
        return {"email": "", "password": "", "dog": "", "broken": "yes"}
    return {k: str(data.get(k) or "").strip() if k != "password" else str(data.get(k) or "") for k in ("email", "password", "dog")}


def _day(value: Any) -> dt.date:
    return dt.date.fromisoformat(str(value)[:10])


def _time(value: Any) -> dt.time:
    text = str(value or "00:00")[:5]
    return dt.time(23, 59) if text == "24:00" else dt.time.fromisoformat(text)


def _monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def _sunday_first(day: dt.date) -> int:
    return (day.weekday() + 1) % 7  # Sniffr counts from Sunday = 0


def _span(walk: dict[str, Any], plan: dict[str, Any] | None) -> tuple[dt.time, dt.time]:
    """The window the family was promised; the walker's own planned time only if there is none."""
    plan = plan or walk.get("client_walk_windows") or walk.get("client_walk_requests") or {}
    start = walk.get("client_window_start") or plan.get("window_start") or walk.get("redeemed_window_start")
    end = walk.get("client_window_end") or plan.get("window_end") or walk.get("redeemed_window_end")
    if not start or not end:
        start = walk.get("scheduled_time") or "00:00"
        until = dt.datetime.combine(dt.date(2000, 1, 1), _time(start)) + dt.timedelta(minutes=walk.get("duration_minutes") or 30)
        end = until.strftime("%H:%M") if until.day == 1 else "23:59"
    return _time(start), _time(end)


def upcoming(
    windows: list[dict[str, Any]], requests: list[dict[str, Any]], walks: list[dict[str, Any]], unconfirmed: set[str],
    dog: str, today: dt.date, days: int = DAYS_AHEAD,
) -> list[Walk]:
    """The same list as Sniffr's Schedule page: weekly windows spread over the days, minus what was skipped, moved or
    canceled, plus one-offs."""
    def ours(row: dict[str, Any]) -> bool:
        return dog in (row.get("dog_ids") or [])

    windows, requests, walks = [w for w in windows if ours(w)], [r for r in requests if ours(r)], [w for w in walks if ours(w)]
    out: dict[str, Walk] = {}
    used: set[str] = set()

    def add(uid: str, day: dt.date, plan: dict[str, Any] | None, walk: dict[str, Any] | None, weekly: bool) -> None:
        start, end = _span(walk or {}, plan)
        out[uid] = Walk(uid, day, start, end, (walk or {}).get("duration_minutes") or (plan or {}).get("walk_length_minutes"),
                        (walk or {}).get("walker_name"), weekly, "unconfirmed" if plan and plan.get("id") in unconfirmed else "booked")

    from_windows = [w for w in walks if w.get("walk_window_id") and not w.get("redeemed_at")]
    for n in range(days):
        day = today + dt.timedelta(days=n)
        for plan in windows:
            if plan.get("day_of_week") != _sunday_first(day):
                continue
            if (plan.get("effective_start") and day < _day(plan["effective_start"])) or (
                    plan.get("effective_end") and day > _day(plan["effective_end"])):
                continue
            mine = [w for w in from_windows if w["walk_window_id"] == plan["id"] and w["id"] not in used]
            walk = next((w for w in mine if _day(w["walk_date"]) == day), None) or next(
                (w for w in mine if _day(w["walk_date"]) != day and _monday(_day(w["walk_date"])) == _monday(day)
                 and (w.get("rescheduled_by_client") or _sunday_first(_day(w["walk_date"])) != plan["day_of_week"])), None)
            if walk:
                used.add(walk["id"])
                if walk.get("status") in OVER or _day(walk["walk_date"]) < today:
                    continue
            add(f"window-{plan['id']}-{day}", _day(walk["walk_date"]) if walk else day, plan, walk, True)
    by_id = {w["id"]: w for w in windows}
    for walk in from_windows:  # a walk whose window no longer covers its day
        if walk["id"] not in used and walk.get("status") not in OVER and _day(walk["walk_date"]) >= today and walk["walk_window_id"] in by_id:
            add(f"walk-{walk['id']}", _day(walk["walk_date"]), by_id[walk["walk_window_id"]], walk, True)
    for plan in requests:
        if plan.get("status") in ("cancelled", "canceled", "rejected"):
            continue
        walk = next((w for w in walks if w.get("walk_request_id") == plan["id"]), None)
        if walk and walk.get("status") in OVER:
            continue
        day = _day((walk or plan)["walk_date"])
        if day >= today:
            add(f"request-{plan['id']}", day, plan, walk, False)
    for walk in walks:  # paid for with a walk credit
        if walk.get("redeemed_at") and walk.get("walk_date") and walk.get("status") not in OVER and _day(walk["walk_date"]) >= today:
            start, end = _span({**walk, "client_window_start": walk.get("redeemed_window_start"),
                                "client_window_end": walk.get("redeemed_window_end")}, {"window_start": None})
            out[f"bank-{walk['id']}"] = Walk(f"bank-{walk['id']}", _day(walk["walk_date"]), start, end, walk.get("duration_minutes"),
                                             walk.get("walker_name"), False, "booked")
    return sorted(out.values(), key=lambda w: (w.date, w.start))


def finished(walks: list[dict[str, Any]], dog: str, today: dt.date) -> list[Walk]:
    out = []
    for w in walks:
        day = _day(w["walk_date"])
        if dog not in (w.get("dog_ids") or []) or not (
                w.get("status") == "completed" or (day < today and w.get("status") in ("in_progress", "scheduled"))) or day > today:
            continue
        start, end = _span(w, None)
        out.append(Walk(f"done-{w['id']}", day, start, end, w.get("duration_minutes"), w.get("walker_name"),
                        bool(w.get("walk_window_id")), "done"))
    return out


def _claims(token: str) -> dict[str, Any]:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


class Sniffr:
    """Signs in when needed and reads the schedule."""

    def __init__(self, session: aiohttp.ClientSession, email: str, password: str, dog: str = "") -> None:
        self._session, self._email, self._password, self._dog = session, email, password, dog
        self._token: str | None = None
        self._tenant: str | None = None
        self.dog_name = "Dog"

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        try:
            async with self._session.request(method, API + path, headers=headers, timeout=aiohttp.ClientTimeout(total=20),
                                             allow_redirects=False, **kw) as resp:
                if resp.status != 200:
                    raise SniffrError(f"{path.split('?')[0]}: {resp.status}", resp.status)
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise SniffrError(f"{path.split('?')[0]}: {type(err).__name__}") from err

    async def _sign_in(self) -> None:
        self._token = None
        try:
            data = await self._call("POST", "/api/auth/login", json={"email": self._email, "password": self._password})
        except SniffrError as err:
            if len(err.args) > 1 and err.args[1] in (400, 401, 403, 404, 422):
                raise SniffrRefused("Sniffr refused the email or password") from None
            raise
        token = data.get("token") if isinstance(data, dict) else None
        if not token:
            raise SniffrError("no token after signing in")
        self._token = token
        self._tenant = (data.get("user") or {}).get("tenant_id") or _claims(token).get("tenant_id")
        if not self._tenant:
            mine = (await self._call("GET", "/api/auth/memberships")).get("memberships") or []
            self._tenant = next((m.get("tenant_id") for m in mine if m.get("tenant_id")), None)
        if not self._tenant:
            raise SniffrError("no dog walker on this account")

    async def walks(self, today: dt.date) -> list[Walk]:
        fresh = self._token is None
        if fresh:
            await self._sign_in()
        try:
            return await self._read(today)
        except SniffrError as err:
            if fresh or len(err.args) < 2 or err.args[1] != 401:
                raise
            await self._sign_in()  # the token ran out
            return await self._read(today)

    async def _read(self, today: dt.date) -> list[Walk]:
        dogs = (await self._call("GET", "/api/dogs/")).get("dogs") or []
        dog = next((d for d in dogs if str(d.get("name", "")).lower() == self._dog.lower()), None) if self._dog else (dogs or [None])[0]
        if not dog:
            raise SniffrError("the dog isn't on this account")
        self.dog_name = dog.get("name") or "Dog"
        first, last = today - dt.timedelta(days=DAYS_BACK), today + dt.timedelta(days=DAYS_AHEAD)
        windows = (await self._call("GET", "/api/client-windows/")).get("windows") or []
        requests = (await self._call("GET", "/api/client-walk-requests/")).get("requests") or []
        walks = (await self._call(
            "GET", f"/api/walks/?tenant_id={self._tenant}&date_from={first}&date_to={last}")).get("walks") or []
        try:
            waiting = (await self._call("GET", "/api/pending-services")).get("pending_services") or []
        except SniffrError:
            waiting = []
        unconfirmed = {i for w in waiting if not w.get("is_confirmed") for i in (w.get("request_id"), w.get("walk_window_id")) if i}
        return finished(walks, dog["id"], today) + upcoming(windows, requests, walks, unconfirmed, dog["id"], today)
