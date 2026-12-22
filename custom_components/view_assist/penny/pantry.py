"""Penny: the family's staples, kept in Grocy, for voice, the wall and Claude.

Grocy (the app on the Pi) holds a short list of staples, each with a minimum. This module
talks to Grocy with the connection of the Grocy integration (its URL and key, read from
that config entry; no key of our own) and gives Penny three things:

- `sensor.penny_pantry`: state = how many staples are low; attribute `items` lists every
  staple (name, amount, unit, minimum, location, group, low). The wall's Pantry screen
  reads it. Refreshed every few minutes and after every change.
- Service `view_assist.penny_pantry` (returns a response):
    action: list    -> the items, low ones first
    action: update  -> items: [{name, action: used|bought|set|out, amount?}]
      used: take `amount` (default 1) out of stock
      bought: add `amount` (default 1)
      set: stock is now exactly `amount`
      out: stock is 0
      add: a new staple (fields unit, location, group, keep = minimum, default 1; amount = how many
           there are now). An existing staple with the same name is just set to `amount`.
  Names are matched loosely ("diaper" finds Diapers). Staples that fall below their
  minimum because of `used`/`out` go on the Grocery list (todo.shopping_list); staples that
  are bought are ticked off it. The response says what changed, what was added to Grocery
  and which names were not found.
- The HA scripts `penny_pantry_status` / `penny_pantry_update` (penny-ai ha/penny_pantry.yaml)
  wrap the service so Claude can use them by voice and from the Claude app (Home Assistant
  connector), for example after reading a photo of the groceries.
"""

from __future__ import annotations

import difflib
import logging
import re
from datetime import timedelta
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE = "penny_pantry"
SENSOR = "sensor.penny_pantry"
GROCERY = "todo.shopping_list"
REFRESH = timedelta(minutes=5)
ACTIONS = ("used", "bought", "set", "out", "add")

ITEM_SCHEMA = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("action", default="used"): vol.In(ACTIONS),
        vol.Optional("amount"): vol.Coerce(float),
        vol.Optional("keep"): vol.Coerce(float),
        vol.Optional("unit"): cv.string,
        vol.Optional("location"): cv.string,
        vol.Optional("group"): cv.string,
    },
    extra=vol.ALLOW_EXTRA,
)


def _norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", str(text).lower()).strip()
    text = re.sub(r"\s+", " ", text)
    words = []
    for w in text.split(" "):
        if len(w) > 3 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("es") and w[-3] in "sxz":
            w = w[:-2]
        elif len(w) > 2 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        words.append(w)
    return " ".join(words)


STOP = {"the", "a", "an", "some", "of", "our", "more", "box", "bag", "pack", "roll", "bottle", "can",
        "carton", "jar", "tub", "gallon", "loaf", "bunch", "baby"}
SYNONYMS = {"veggie": "vegetable", "veggy": "vegetable", "tp": "toilet paper", "pb": "peanut butter", "oj": "orange juice",
            "detergent": "laundry detergent", "pod": "dishwasher pod", "nappy": "diaper", "nappie": "diaper"}


def _words(text: str) -> list[str]:
    out = []
    for w in _norm(text).split(" "):
        w = SYNONYMS.get(w, w)
        out.extend(x for x in w.split(" ") if x and x not in STOP)
    return out


def match(name: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Find the staple a spoken or written name means; None when unknown or ambiguous."""
    want = _norm(name)
    if not want:
        return None
    by = {_norm(i["name"]): i for i in items}
    if want in by:
        return by[want]
    q = set(_words(name))
    if not q:
        return None
    full = [i for i in items if q >= set(_words(i["name"])) or set(_words(i["name"])) >= q]
    if len(full) == 1:
        return full[0]
    if len(full) > 1:
        exact = [i for i in full if set(_words(i["name"])) == q]
        return exact[0] if len(exact) == 1 else None
    close = difflib.get_close_matches(" ".join(sorted(q)), [" ".join(sorted(_words(i["name"]))) for i in items], n=2, cutoff=0.8)
    if len(close) == 1:
        return next(i for i in items if " ".join(sorted(_words(i["name"]))) == close[0])
    return None


def _num(value: Any) -> float:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def _clean(n: float) -> float | int:
    return int(n) if float(n).is_integer() else n


class Pantry:
    """Grocy client plus the sensor."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.items: list[dict[str, Any]] = []

    def _conn(self) -> tuple[str, dict[str, str], bool] | None:
        entries = self.hass.config_entries.async_entries("grocy")
        if not entries:
            return None
        d = {**entries[0].data, **entries[0].options}
        url = str(d.get("url", "")).rstrip("/")
        port = d.get("port")
        base = f"{url}:{port}/api" if port and not re.search(r":\d+$", url) else f"{url}/api"
        return base, {"GROCY-API-KEY": str(d.get("api_key", "")), "Accept": "application/json"}, bool(d.get("verify_ssl", False))

    async def _req(self, method: str, path: str, body: Any = None) -> Any:
        conn = self._conn()
        if not conn:
            raise RuntimeError("The Grocy integration is not set up")
        base, headers, verify = conn
        session = async_get_clientsession(self.hass, verify_ssl=verify)
        async with session.request(method, f"{base}/{path}", json=body, headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=15)) as resp:
            text = await resp.text()
            if resp.status >= 300:
                raise RuntimeError(f"Grocy {method} {path}: {resp.status} {text[:200]}")
            return await resp.json(content_type=None) if text else None

    async def refresh(self) -> list[dict[str, Any]]:
        products = await self._req("GET", "objects/products") or []
        stock = await self._req("GET", "stock") or []
        units = {u["id"]: u for u in (await self._req("GET", "objects/quantity_units") or [])}
        locs = {x["id"]: x["name"] for x in (await self._req("GET", "objects/locations") or [])}
        groups = {x["id"]: x["name"] for x in (await self._req("GET", "objects/product_groups") or [])}
        have = {s["product_id"]: _num(s.get("amount_aggregated", s.get("amount"))) for s in stock}
        items = []
        for p in products:
            if str(p.get("active", 1)) == "0":
                continue
            minimum = _num(p.get("min_stock_amount"))
            amount = have.get(p["id"], 0.0)
            unit = units.get(p.get("qu_id_stock")) or {}
            items.append({
                "id": p["id"],
                "name": p["name"],
                "amount": _clean(amount),
                "min": _clean(minimum),
                "unit": unit.get("name") or "",
                "unit_plural": unit.get("name_plural") or unit.get("name") or "",
                "location": locs.get(p.get("location_id"), ""),
                "group": groups.get(p.get("product_group_id"), "") or locs.get(p.get("location_id"), ""),
                "low": bool(minimum > 0 and amount < minimum) or (minimum <= 0 and amount <= 0),
                "staple": minimum > 0,
            })
        items.sort(key=lambda i: (not i["low"], i["group"], i["name"].lower()))
        self.items = items
        low = [i for i in items if i["low"] and i["staple"]]
        self.hass.states.async_set(SENSOR, len(low), {
            "friendly_name": "Pantry: staples running low",
            "icon": "mdi:cupboard-outline",
            "unit_of_measurement": "items",
            "items": items,
            "low": [i["name"] for i in low],
            "updated": dt_util.now().isoformat(timespec="seconds"),
        })
        return items

    async def _by_name(self, path: str, name: str | None, create: dict[str, Any] | None = None) -> Any:
        """Id of the Grocy object (location, product group, unit) with this name; made when `create` is given."""
        if not name:
            return None
        rows = await self._req("GET", f"objects/{path}") or []
        want = _norm(name)
        for r in rows:
            if want in (_norm(r.get("name", "")), _norm(r.get("name_plural") or "")):
                return r["id"]
        if create is None:
            return None
        made = await self._req("POST", f"objects/{path}", {"name": name, **create})
        return (made or {}).get("created_object_id")

    async def add(self, ch: dict[str, Any]) -> dict[str, Any]:
        """Make a new staple in Grocy and put `amount` in stock."""
        name = ch["name"].strip()
        name = name[:1].upper() + name[1:]
        unit_name = (ch.get("unit") or "Piece").strip().capitalize()
        unit = await self._by_name("quantity_units", unit_name, {"name_plural": unit_name + "s"})
        loc = await self._by_name("locations", ch.get("location") or "Pantry")
        if loc is None:
            locs = await self._req("GET", "objects/locations") or []
            loc = locs[0]["id"] if locs else None
        group = await self._by_name("product_groups", ch.get("group") or ch.get("location") or "Pantry")
        body: dict[str, Any] = {"name": name, "location_id": loc, "min_stock_amount": ch.get("keep", 1)}
        if group is not None:
            body["product_group_id"] = group
        # Units: the same unit for every role this Grocy version has (3.x has stock/purchase, 4.x more).
        products = await self._req("GET", "objects/products") or []
        roles = [k for k in ("qu_id_stock", "qu_id_purchase", "qu_id_consume", "qu_id_price")
                 if not products or k in products[0]]
        body.update({k: unit for k in roles})
        made = await self._req("POST", "objects/products", body)
        pid = (made or {}).get("created_object_id")
        amount = ch.get("amount") or 0
        if pid and amount > 0:
            await self._req("POST", f"stock/products/{pid}/add", {"amount": amount})
        return {"id": pid, "name": name, "now": _clean(amount), "keep": _clean(ch.get("keep", 1)), "unit": unit_name}

    async def _grocery_names(self) -> dict[str, dict[str, Any]]:
        try:
            resp = await self.hass.services.async_call(
                "todo", "get_items", {"entity_id": GROCERY, "status": "needs_action"},
                blocking=True, return_response=True)
        except Exception:  # noqa: BLE001
            return {}
        out = {}
        for it in (resp or {}).get(GROCERY, {}).get("items", []):
            out[_norm(it.get("summary", ""))] = it
        return out

    async def update(self, changes: list[dict[str, Any]], grocery: bool = True) -> dict[str, Any]:
        if not self.items:
            await self.refresh()
        done, unknown = [], []
        went_low, bought = [], []
        new_staples = []
        for ch in changes:
            if ch.get("action") == "add":
                same = next((i for i in self.items if _norm(i["name"]) == _norm(ch["name"])), None)
                if not same:
                    new_staples.append(await self.add(ch))
                    continue
                ch = {**ch, "action": "set"}
            item = match(ch["name"], self.items)
            if not item:
                unknown.append(ch["name"])
                continue
            act = ch.get("action", "used")
            cur = float(item["amount"])
            n = ch.get("amount")
            if act == "used":
                new = max(0.0, cur - (n if n is not None else 1))
            elif act == "bought":
                new = cur + (n if n is not None else 1)
            elif act == "set":
                new = max(0.0, n if n is not None else 0)
            else:  # out
                new = 0.0
            if new != cur:
                await self._req("POST", f"stock/products/{item['id']}/inventory", {"new_amount": new})
            minimum = float(item["min"])
            done.append({"name": item["name"], "action": act, "before": _clean(cur), "now": _clean(round(new, 2)),
                         "unit": item["unit"] if new == 1 else item["unit_plural"]})
            if act in ("used", "out") and minimum > 0 and new < minimum:
                went_low.append(item["name"])
            if act in ("bought", "set") and (minimum <= 0 or new >= minimum):
                bought.append(item["name"])
        added, ticked = [], []
        if grocery and (went_low or bought):
            on_list = await self._grocery_names()
            for name in went_low:
                if _norm(name) in on_list:
                    continue
                await self.hass.services.async_call("todo", "add_item", {"item": name},
                                                    target={"entity_id": GROCERY}, blocking=True)
                added.append(name)
            for name in bought:
                it = on_list.get(_norm(name))
                if it:
                    await self.hass.services.async_call("todo", "update_item",
                                                        {"item": it.get("uid") or it.get("summary"), "status": "completed"},
                                                        target={"entity_id": GROCERY}, blocking=True)
                    ticked.append(name)
        items = await self.refresh()
        return {
            "changed": done,
            "new_staples": new_staples,
            "not_found": unknown,
            "added_to_grocery": added,
            "ticked_off_grocery": ticked,
            "low_now": [i["name"] for i in items if i["low"] and i["staple"]],
            "staples": [i["name"] for i in items] if unknown else None,
        }


@callback
def async_setup(hass: HomeAssistant, entry: Any) -> None:
    """Start the pantry bridge. Safe to call once per Home Assistant start."""
    if hass.data.get(f"{DOMAIN}_penny_pantry"):
        return
    pantry = Pantry(hass)
    hass.data[f"{DOMAIN}_penny_pantry"] = pantry

    async def refresh(_now: Any = None) -> None:
        if not pantry._conn():  # noqa: SLF001
            return
        try:
            await pantry.refresh()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Penny pantry: could not read Grocy: %s", err)

    entry.async_on_unload(async_track_time_interval(hass, refresh, REFRESH))
    hass.async_create_task(refresh())

    async def handle(call: ServiceCall) -> dict[str, Any]:
        action = call.data.get("action", "list")
        if action == "list":
            items = await pantry.refresh()
            return {"items": items, "low": [i["name"] for i in items if i["low"] and i["staple"]]}
        changes = [ITEM_SCHEMA(i) for i in call.data.get("items") or []]
        return await pantry.update(changes, bool(call.data.get("grocery", True)))

    if not hass.services.has_service(DOMAIN, SERVICE):
        hass.services.async_register(
            DOMAIN,
            SERVICE,
            handle,
            schema=vol.Schema({
                vol.Optional("action", default="list"): vol.In(("list", "update")),
                vol.Optional("items"): vol.All(cv.ensure_list, [dict]),
                vol.Optional("grocery", default=True): cv.boolean,
            }),
            supports_response=SupportsResponse.OPTIONAL,
        )

    @callback
    def cleanup() -> None:
        hass.data.pop(f"{DOMAIN}_penny_pantry", None)
        hass.services.async_remove(DOMAIN, SERVICE)

    entry.async_on_unload(cleanup)
