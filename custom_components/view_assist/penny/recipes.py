"""Penny: the family recipe book (Mealie) for voice, the wall and Claude.

Talks to Mealie with the connection of the Mealie integration (its URL and token, read from that
config entry; no token of our own), like pantry.py does for Grocy. One service,
`view_assist.penny_recipes` (returns a response), with `action`:

  book                 every recipe: id, name, tags, time, rating, ingredients, family notes,
                       times made / last made / next planned (from the meal plan)
  read     recipe      one recipe in full, notes numbered, each ingredient checked against the pantry
  note     recipe, note_action add|change|remove, text, which
                       the family's notes on a recipe ("sub rice for orzo"). `which` is the note's
                       number (1 = first) or words from it; change/remove need it
  check    recipes | start,end
                       what to buy for recipes (or the planned meals between two dates): each
                       ingredient is have (staple in stock), buy (staple low, or not a staple) or
                       on_list (already on Grocery)
  shop     same as check, then puts the buy items on Grocery (todo.shopping_list)
  ideas    count       Sunday dinner ideas for the coming week's free nights; kept in
                       sensor.penny_dinner_ideas until planned or dismissed
  ideas_status         the current ideas
  plan_ideas dates?    puts the ideas (or only those dates) on the meal plan
  swap_idea  date      another recipe for that night
  drop_idea  date      leaves that night out
  dismiss_ideas        clears them

Times made: each different day up to today that a recipe was on the meal plan counts once
(the same rule as Penny Beacon's Recipes screen).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from . import recipe_logic as logic

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_recipes"
IDEAS_SENSOR = "sensor.penny_dinner_ideas"
PANTRY_SENSOR = "sensor.penny_pantry"
GROCERY = "todo.shopping_list"
CALENDARS = ("calendar.grana_family", "calendar.jonathan_grana_personal", "calendar.steph_grana_personal")
BOOK_TTL = 120  # seconds
PLAN_AHEAD_DAYS = 60
DINNER_FROM, DINNER_TO = 16, 20  # an event touching 4 to 8 PM makes a busy night
OUT_WORDS = re.compile(r"\b(dinner|restaurant|reservation|takeout|take-out|eating out|date night|party|wedding)\b", re.I)
ACTIONS = ("book", "read", "note", "check", "shop", "ideas", "ideas_status", "plan_ideas", "swap_idea",
           "drop_idea", "dismiss_ideas")


class RecipeError(Exception):
    """A problem worth telling the family about."""


class Recipes:
    """Mealie client, the recipe book cache and the dinner ideas."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.scope = "households"
        self._book: list[dict[str, Any]] | None = None
        self._book_at = 0.0
        self._lock = asyncio.Lock()
        self.ideas: dict[str, Any] = {"ideas": [], "week": None, "created": None}

    # --- Mealie -----------------------------------------------------------------------

    def _conn(self) -> tuple[str, dict[str, str], bool] | None:
        entries = self.hass.config_entries.async_entries("mealie")
        if not entries:
            return None
        d = {**entries[0].data, **entries[0].options}
        host = str(d.get("host", "")).rstrip("/")
        token = str(d.get("api_token") or d.get("token") or "")
        if not host or not token:
            return None
        return host, {"Authorization": f"Bearer {token}", "Accept": "application/json"}, bool(d.get("verify_ssl", False))

    async def _req(self, method: str, path: str, body: Any = None, params: dict[str, str] | None = None) -> Any:
        conn = self._conn()
        if not conn:
            raise RecipeError("The Mealie integration is not set up")
        base, headers, verify = conn
        session = async_get_clientsession(self.hass, verify_ssl=verify)
        async with session.request(method, f"{base}/api/{path}", json=body, params=params, headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=20)) as resp:
            text = await resp.text()
            if resp.status >= 300:
                raise RecipeError(f"Mealie {method} {path}: {resp.status} {text[:200]}")
            return await resp.json(content_type=None) if text else None

    async def _plan(self, start: str, end: str) -> list[dict[str, Any]]:
        params = {"start_date": start, "end_date": end, "page": "1", "perPage": "-1",
                  "orderBy": "date", "orderDirection": "asc"}
        try:
            body = await self._req("GET", f"{self.scope}/mealplans", params=params)
        except RecipeError as err:
            if " 404 " not in str(err) or self.scope == "groups":
                raise
            self.scope = "groups"  # Mealie before v2
            body = await self._req("GET", f"{self.scope}/mealplans", params=params)
        return (body or {}).get("items", []) if isinstance(body, dict) else (body or [])

    def _today(self) -> str:
        return dt_util.now().date().isoformat()

    async def stats(self) -> dict[str, dict[str, Any]]:
        today = dt_util.now().date()
        end = (today + timedelta(days=PLAN_AHEAD_DAYS)).isoformat()
        return logic.plan_stats(await self._plan("2000-01-01", end), today.isoformat())

    async def book(self, fresh: bool = False) -> list[dict[str, Any]]:
        """Every recipe in full (ingredients, steps, notes), cached for a couple of minutes."""
        async with self._lock:
            if self._book is not None and not fresh and time.monotonic() - self._book_at < BOOK_TTL:
                return self._book
            listing = await self._req("GET", "recipes", params={"page": "1", "perPage": "-1", "orderBy": "name",
                                                               "orderDirection": "asc"})
            slugs = [r["slug"] for r in (listing or {}).get("items", []) if r.get("slug")]
            sem = asyncio.Semaphore(4)

            async def one(slug: str) -> dict[str, Any] | None:
                async with sem:
                    try:
                        return await self._req("GET", f"recipes/{slug}")
                    except RecipeError as err:
                        _LOGGER.warning("Penny recipes: %s", err)
                        return None

            full = [r for r in await asyncio.gather(*(one(s) for s in slugs)) if r]
            self._book = full
            self._book_at = time.monotonic()
            return full

    async def _find(self, recipe: str) -> dict[str, Any]:
        key = str(recipe or "").strip()
        if not key:
            raise RecipeError("Which recipe?")
        book = await self.book()
        for r in book:
            if key in (r.get("slug"), r.get("id")):
                return r
        want = logic.norm(key)
        named = [r for r in book if logic.norm(r.get("name", "")) == want]
        if not named:
            named = [r for r in book if set(logic.words(key)) <= set(logic.words(r.get("name", "")))]
        if len(named) == 1:
            return named[0]
        if len(named) > 1:
            raise RecipeError(f"More than one recipe matches {key}: " + ", ".join(r["name"] for r in named))
        raise RecipeError(f"No saved recipe called {key}")

    # --- shaping ----------------------------------------------------------------------

    @staticmethod
    def _ingredients(r: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for i in r.get("recipeIngredient") or []:
            if i.get("title"):
                out.append({"section": i["title"]})
            line = (i.get("display") or i.get("note") or i.get("originalText") or "").strip()
            food = (i.get("food") or {}).get("name") if isinstance(i.get("food"), dict) else None
            if not line and not food:
                continue
            name, amount = logic.ingredient_name(line or food, food)
            out.append({"text": line or food, "item": name, "amount": amount})
        return out

    @staticmethod
    def _notes(r: dict[str, Any]) -> list[str]:
        return [((n.get("title") + ": ") if n.get("title") else "") + (n.get("text") or "") for n in r.get("notes") or []]

    def _summary(self, r: dict[str, Any], stats: dict[str, Any]) -> dict[str, Any]:
        s = stats.get(r.get("id")) or {}
        secs = r.get("totalTimeSeconds") or r.get("performTimeSeconds")
        mins = (int(secs) // 60 if isinstance(secs, (int, float)) and secs > 0 else None) \
            or logic.minutes(r.get("totalTime")) or logic.minutes(r.get("performTime"))
        return {
            "id": r.get("slug"),
            "name": r.get("name"),
            "tags": [t.get("name") for t in r.get("tags") or [] if t.get("name")],
            "categories": [c.get("name") for c in r.get("recipeCategory") or [] if c.get("name")],
            "about": (r.get("description") or "")[:200],
            "minutes": mins,
            "servings": r.get("recipeYield") or "",
            "rating": r.get("rating"),
            "times_made": s.get("times_made", 0),
            "last_made": s.get("last_made"),
            "next_planned": s.get("next_planned"),
        }

    async def staples(self) -> list[dict[str, Any]]:
        st = self.hass.states.get(PANTRY_SENSOR)
        items = list((st.attributes.get("items") if st else None) or [])
        if not items:
            pantry = self.hass.data.get(f"{DOMAIN}_penny_pantry")
            if pantry is not None:
                try:
                    items = await pantry.refresh()
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Penny recipes: no pantry: %s", err)
        return items

    async def _grocery(self) -> dict[str, dict[str, Any]]:
        try:
            resp = await self.hass.services.async_call(
                "todo", "get_items", {"entity_id": GROCERY, "status": "needs_action"},
                blocking=True, return_response=True)
        except Exception:  # noqa: BLE001
            return {}
        out = {}
        for it in (resp or {}).get(GROCERY, {}).get("items", []):
            name, _ = logic.ingredient_name(it.get("summary", ""))
            out[" ".join(logic.words(name or it.get("summary", "")))] = it
        return out

    @staticmethod
    def _pantry_status(item: str, staples: list[dict[str, Any]], on_list: dict[str, Any], line: str = "") -> dict[str, Any]:
        s = logic.staple_for(item, staples, line)
        key = " ".join(logic.words(item))
        res: dict[str, Any] = {"staple": s["name"] if s else None}
        if logic.is_basic(item):
            res["status"] = "have"
            res["staple"] = None
            res["basic"] = True
        elif key and key in on_list:
            res["status"] = "on_list"
        elif s and not s.get("low") and float(s.get("amount") or 0) > 0:
            res["status"] = "have"
            res["in_stock"] = f"{s.get('amount')} {s.get('unit_plural') or s.get('unit') or ''}".strip()
        else:
            res["status"] = "buy"
            if s:
                res["why"] = "running low" if float(s.get("amount") or 0) > 0 else "out"
        return res

    # --- actions ----------------------------------------------------------------------

    async def a_book(self) -> dict[str, Any]:
        book, stats = await asyncio.gather(self.book(), self.stats())
        out = []
        for r in book:
            x = self._summary(r, stats)
            x["ingredients"] = [i.get("item") or i.get("text") for i in self._ingredients(r) if "section" not in i]
            x["family_notes"] = self._notes(r)
            out.append(x)
        return {"today": self._today(), "recipes": out}

    async def a_read(self, recipe: str) -> dict[str, Any]:
        r = await self._find(recipe)
        stats, staples, on_list = await asyncio.gather(self.stats(), self.staples(), self._grocery())
        ings = []
        for i in self._ingredients(r):
            if "section" in i:
                ings.append({"section": i["section"]})
                continue
            ings.append({"text": i["text"], "item": i["item"], "amount": i["amount"],
                         **self._pantry_status(i["item"], staples, on_list, i["text"])})
        x = self._summary(r, stats)
        x.update({
            "image_id": r.get("id"),
            "source": r.get("orgURL") or "",
            "family_notes": [{"number": n + 1, "note": t} for n, t in enumerate(self._notes(r))],
            "ingredients": ings,
            "steps": [s.get("text", "") for s in r.get("recipeInstructions") or []],
            "today": self._today(),
        })
        return x

    async def a_note(self, recipe: str, note_action: str, text: str | None, which: Any) -> dict[str, Any]:
        r = await self._find(recipe)
        notes = [dict(n) for n in (r.get("notes") or [])]
        text = (text or "").strip()

        def pick() -> int:
            if which in (None, ""):
                if len(notes) == 1:
                    return 0
                raise RecipeError("Which note? Give its number or a few words from it")
            w = str(which).strip()
            if w.isdigit():
                n = int(w) - 1
                if 0 <= n < len(notes):
                    return n
                raise RecipeError(f"There are {len(notes)} notes on {r['name']}")
            want = set(logic.words(w))
            hits = [k for k, n in enumerate(notes)
                    if want and want <= set(logic.words((n.get("title") or "") + " " + (n.get("text") or "")))]
            if len(hits) == 1:
                return hits[0]
            raise RecipeError(f"No single note on {r['name']} matches \"{w}\"" if not hits
                              else f"More than one note on {r['name']} matches \"{w}\"")

        if note_action == "add":
            if not text:
                raise RecipeError("What should the note say?")
            notes.append({"title": "", "text": text})
            done = f"Added to {r['name']}: {text}"
        elif note_action == "change":
            if not text:
                raise RecipeError("What should the note say now?")
            k = pick()
            old = notes[k].get("text", "")
            notes[k]["text"] = text
            done = f"Changed note {k + 1} on {r['name']} from \"{old}\" to \"{text}\""
        elif note_action == "remove":
            k = pick()
            old = notes.pop(k)
            done = f"Removed from {r['name']}: {old.get('text', '')}"
        else:
            raise RecipeError("note_action must be add, change or remove")
        await self._req("PATCH", f"recipes/{r['slug']}", {"notes": notes})
        fresh = await self._req("GET", f"recipes/{r['slug']}")
        if self._book is not None:
            self._book = [fresh if x.get("slug") == r["slug"] else x for x in self._book]
        self.hass.bus.async_fire("penny_open", {"view": "refresh_recipe", "recipe": r["slug"]})
        return {"done": done, "recipe": r["slug"], "name": r["name"],
                "family_notes": [{"number": n + 1, "note": t} for n, t in enumerate(self._notes(fresh))]}

    async def _recipes_for(self, recipes: list[str] | None, start: str | None, end: str | None) -> list[dict[str, Any]]:
        chosen: list[dict[str, Any]] = []
        for key in recipes or []:
            r = await self._find(key)
            if r not in chosen:
                chosen.append(r)
        if start or end:
            s = start or self._today()
            e = end or (datetime.fromisoformat(s).date() + timedelta(days=6)).isoformat()
            ids = []
            for p in await self._plan(s, e):
                rid = p.get("recipeId") or (p.get("recipe") or {}).get("id")
                if rid and rid not in ids:
                    ids.append(rid)
            book = await self.book()
            for rid in ids:
                r = next((x for x in book if x.get("id") == rid), None)
                if r and r not in chosen:
                    chosen.append(r)
        if not chosen:
            raise RecipeError("No recipes to shop for")
        return chosen

    async def a_check(self, recipes: list[str] | None, start: str | None, end: str | None) -> dict[str, Any]:
        chosen = await self._recipes_for(recipes, start, end)
        staples, on_list = await asyncio.gather(self.staples(), self._grocery())
        merged: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        for r in chosen:
            for i in self._ingredients(r):
                if "section" in i or not i.get("item"):
                    continue
                key = " ".join(logic.words(i["item"])) or i["item"].lower()
                if key not in merged:
                    st = self._pantry_status(i["item"], staples, on_list, i["text"])
                    merged[key] = {"item": i["item"][:1].upper() + i["item"][1:], "for": [], "amounts": [], **st}
                    order.append(key)
                m = merged[key]
                if r["name"] not in m["for"]:
                    m["for"].append(r["name"])
                if i.get("amount"):
                    m["amounts"].append(i["amount"])
        rows = [merged[k] for k in order]
        return {
            "recipes": [r["name"] for r in chosen],
            "buy": [x for x in rows if x["status"] == "buy"],
            "have": [x for x in rows if x["status"] == "have"],
            "on_list": [x for x in rows if x["status"] == "on_list"],
        }

    async def a_shop(self, recipes: list[str] | None, start: str | None, end: str | None) -> dict[str, Any]:
        res = await self.a_check(recipes, start, end)
        added = []
        for x in res["buy"]:
            desc = " · ".join(p for p in ["; ".join(x["amounts"][:3]), "For " + ", ".join(x["for"])] if p)
            await self.hass.services.async_call("todo", "add_item", {"item": x["item"], "description": desc[:250]},
                                                target={"entity_id": GROCERY}, blocking=True)
            added.append(x["item"])
        return {
            "recipes": res["recipes"],
            "added_to_grocery": added,
            "already_have": [f"{x['item']} ({x.get('in_stock') or 'in stock'})" for x in res["have"]],
            "already_on_list": [x["item"] for x in res["on_list"]],
        }

    # --- dinner ideas -----------------------------------------------------------------

    async def _nights(self, days: list[str]) -> tuple[list[str], set[str], dict[str, str]]:
        """Free nights (no dinner planned, not out), busy nights and why."""
        if not days:
            return [], set(), {}
        planned = {str(p.get("date"))[:10] for p in await self._plan(days[0], days[-1])
                   if (p.get("entryType") or "dinner") == "dinner"}
        tz = dt_util.get_default_time_zone()
        start = datetime.fromisoformat(days[0]).replace(tzinfo=tz)
        end = datetime.fromisoformat(days[-1]).replace(tzinfo=tz) + timedelta(days=1)
        busy: set[str] = set()
        out: set[str] = set()
        reasons: dict[str, str] = {}
        cals = [c for c in CALENDARS if self.hass.states.get(c)]
        if cals:
            try:
                resp = await self.hass.services.async_call(
                    "calendar", "get_events",
                    {"entity_id": cals, "start_date_time": start.isoformat(), "end_date_time": end.isoformat()},
                    blocking=True, return_response=True)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Penny recipes: calendar: %s", err)
                resp = {}
            for cal in (resp or {}).values():
                for ev in cal.get("events", []):
                    s, e = str(ev.get("start", "")), str(ev.get("end", ""))
                    if "T" not in s:
                        continue  # all-day events don't decide dinner
                    sd = dt_util.as_local(datetime.fromisoformat(s))
                    ed = dt_util.as_local(datetime.fromisoformat(e)) if "T" in e else sd
                    day = sd.date().isoformat()
                    if day not in days:
                        continue
                    if sd.hour < DINNER_TO and (ed.hour > DINNER_FROM or ed.date() > sd.date()):
                        title = ev.get("summary") or "something on the calendar"
                        if OUT_WORDS.search(title):
                            out.add(day)
                            reasons[day] = f"out: {title}"
                        else:
                            busy.add(day)
                            reasons.setdefault(day, f"busy: {title}")
        free = [d for d in days if d not in planned and d not in out]
        return free, busy & set(free), reasons

    def _publish(self) -> None:
        ideas = self.ideas.get("ideas") or []
        self.hass.states.async_set(IDEAS_SENSOR, len(ideas), {
            "friendly_name": "Dinner ideas",
            "icon": "mdi:silverware-fork-knife",
            "ideas": ideas,
            "week": self.ideas.get("week"),
            "created": self.ideas.get("created"),
            "nights": self.ideas.get("nights", {}),
        })

    def _idea_label(self, idea: dict[str, Any]) -> dict[str, Any]:
        d = datetime.fromisoformat(idea["date"]).date()
        idea["day"] = d.strftime("%A")
        return idea

    async def a_ideas(self, count: int, start: str | None = None) -> dict[str, Any]:
        today = dt_util.now().date()
        first = datetime.fromisoformat(start).date() if start else today + timedelta(days=1)
        days = [(first + timedelta(days=n)).isoformat() for n in range(7)]
        book, stats = await asyncio.gather(self.book(), self.stats())
        free, busy, reasons = await self._nights(days)
        rows = [{**self._summary(r, stats), "id": r.get("id"), "slug": r.get("slug")} for r in book]
        ideas = logic.pick_ideas(rows, stats, today=today.isoformat(), free_nights=free, busy_nights=busy, count=count)
        for i in ideas:
            r = next((x for x in book if x.get("id") == i["recipe_id"]), {})
            i["image_id"] = r.get("id")
            self._idea_label(i)
        self.ideas = {"ideas": ideas, "week": days[0], "created": dt_util.now().isoformat(timespec="seconds"),
                      "nights": reasons, "count": count, "free": free, "busy": sorted(busy)}
        self._publish()
        return self._ideas_response()

    def _ideas_response(self) -> dict[str, Any]:
        i = self.ideas
        return {"ideas": [{k: v for k, v in x.items() if k in ("date", "day", "recipe", "name", "why", "quick")}
                          for x in i.get("ideas") or []],
                "week_from": i.get("week"), "busy_or_out": i.get("nights", {}),
                "planned": False}

    async def a_swap(self, day: str) -> dict[str, Any]:
        ideas = self.ideas.get("ideas") or []
        cur = next((x for x in ideas if x["date"] == day), None)
        if not cur:
            raise RecipeError(f"No dinner idea for {day}")
        book, stats = await asyncio.gather(self.book(), self.stats())
        rows = [{**self._summary(r, stats), "id": r.get("id"), "slug": r.get("slug")} for r in book]
        avoid = {x["recipe_id"] for x in ideas} | set(self.ideas.get("swapped", {}).get(day, []))
        busy = set(self.ideas.get("busy") or [])
        new = logic.pick_ideas(rows, stats, today=dt_util.now().date().isoformat(), free_nights=[day],
                               busy_nights=busy & {day}, count=1, avoid=avoid)
        if not new:
            # Out of fresh ideas: go round again, skipping only the ones on screen.
            self.ideas.setdefault("swapped", {})[day] = []
            new = logic.pick_ideas(rows, stats, today=dt_util.now().date().isoformat(), free_nights=[day],
                                   busy_nights=busy & {day}, count=1, avoid={x["recipe_id"] for x in ideas})
        if not new:
            raise RecipeError("No other recipe fits that night")
        self.ideas.setdefault("swapped", {}).setdefault(day, []).append(cur["recipe_id"])
        n = new[0]
        n["image_id"] = n["recipe_id"]
        self._idea_label(n)
        self.ideas["ideas"] = sorted([x for x in ideas if x["date"] != day] + [n], key=lambda x: x["date"])
        self._publish()
        return self._ideas_response()

    async def a_drop(self, day: str) -> dict[str, Any]:
        self.ideas["ideas"] = [x for x in self.ideas.get("ideas") or [] if x["date"] != day]
        self._publish()
        return self._ideas_response()

    async def a_dismiss(self) -> dict[str, Any]:
        self.ideas = {"ideas": [], "week": None, "created": None}
        self._publish()
        return {"dismissed": True}

    async def a_plan_ideas(self, dates: list[str] | None) -> dict[str, Any]:
        ideas = self.ideas.get("ideas") or []
        chosen = [x for x in ideas if not dates or x["date"] in dates]
        if not chosen:
            raise RecipeError("There are no dinner ideas to plan")
        planned = []
        for x in chosen:
            await self._req("POST", f"{self.scope}/mealplans",
                            {"date": x["date"], "entryType": "dinner", "title": "", "text": "", "recipeId": x["recipe_id"]})
            planned.append(f"{x['day']} {x['date']}: {x['name']}")
        self.ideas["ideas"] = [x for x in ideas if x not in chosen]
        self._publish()
        self.hass.bus.async_fire("penny_open", {"view": "refresh_meals"})
        return {"planned": planned, "still_open": [x["name"] for x in self.ideas["ideas"]]}


@callback
def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Register view_assist.penny_recipes. Safe to call once per Home Assistant start."""
    if hass.data.get(f"{DOMAIN}_penny_recipes"):
        return
    rec = Recipes(hass)
    hass.data[f"{DOMAIN}_penny_recipes"] = rec
    rec._publish()  # noqa: SLF001

    async def handle(call: ServiceCall) -> dict[str, Any]:
        d = call.data
        a = d.get("action", "book")
        try:
            if a == "book":
                return await rec.a_book()
            if a == "read":
                return await rec.a_read(d.get("recipe", ""))
            if a == "note":
                return await rec.a_note(d.get("recipe", ""), d.get("note_action", "add"), d.get("text"), d.get("which"))
            if a in ("check", "shop"):
                fn = rec.a_check if a == "check" else rec.a_shop
                return await fn(d.get("recipes"), d.get("start"), d.get("end"))
            if a == "ideas":
                return await rec.a_ideas(int(d.get("count", 3)), d.get("start"))
            if a == "ideas_status":
                return rec._ideas_response()  # noqa: SLF001
            if a == "plan_ideas":
                return await rec.a_plan_ideas(d.get("dates"))
            if a == "swap_idea":
                return await rec.a_swap(str(d.get("date", "")))
            if a == "drop_idea":
                return await rec.a_drop(str(d.get("date", "")))
            if a == "dismiss_ideas":
                return await rec.a_dismiss()
        except RecipeError as err:
            return {"error": str(err)}
        return {"error": f"Unknown action {a}"}

    if not hass.services.has_service(DOMAIN, SERVICE):
        hass.services.async_register(
            DOMAIN,
            SERVICE,
            handle,
            schema=vol.Schema({
                vol.Optional("action", default="book"): vol.In(ACTIONS),
                vol.Optional("recipe"): cv.string,
                vol.Optional("recipes"): vol.All(cv.ensure_list, [cv.string]),
                vol.Optional("note_action"): vol.In(("add", "change", "remove")),
                vol.Optional("text"): cv.string,
                vol.Optional("which"): vol.Any(cv.string, int),
                vol.Optional("start"): cv.string,
                vol.Optional("end"): cv.string,
                vol.Optional("date"): cv.string,
                vol.Optional("dates"): vol.All(cv.ensure_list, [cv.string]),
                vol.Optional("count", default=3): vol.All(vol.Coerce(int), vol.Range(min=1, max=7)),
            }, extra=vol.ALLOW_EXTRA),
            supports_response=SupportsResponse.OPTIONAL,
        )

    @callback
    def cleanup() -> None:
        hass.data.pop(f"{DOMAIN}_penny_recipes", None)
        hass.services.async_remove(DOMAIN, SERVICE)

    entry.async_on_unload(cleanup)
