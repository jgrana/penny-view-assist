"""Penny: recipe logic with no Home Assistant imports, so it can be tested on its own.

Used by penny/recipes.py:
- ingredient_name: "2 tbsp extra-virgin olive oil, divided" -> ("extra-virgin olive oil", "2 tbsp")
- staple_for: which Grocy staple an ingredient is, if any ("olive oil" -> Olive oil)
- plan_stats: times made, last made and next planned per recipe, from meal plan entries
- pick_ideas: the Sunday dinner ideas
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

# --- words -------------------------------------------------------------------------------

STOP = {"the", "a", "an", "some", "of", "our", "more", "fresh", "freshly", "about", "and", "or", "plus", "for"}
SYNONYMS = {"veggie": "vegetable", "scallion": "green onion", "cilantro": "coriander", "stock": "broth",
            "evoo": "olive oil", "garbanzo": "chickpea"}


def norm(text: str) -> str:
    """Lower case, punctuation out, simple plurals to singular."""
    text = re.sub(r"[^a-z0-9 ]+", " ", str(text).lower()).strip()
    text = re.sub(r"\s+", " ", text)
    words = []
    for w in text.split(" "):
        if len(w) > 4 and w.endswith("oes"):
            w = w[:-2]  # tomatoes -> tomato
        elif len(w) > 3 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("es") and w[-3] in "sxz":
            w = w[:-2]
        elif len(w) > 2 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        words.append(w)
    return " ".join(words)


def words(text: str) -> list[str]:
    out: list[str] = []
    for w in norm(text).split(" "):
        w = SYNONYMS.get(w, w)
        out.extend(x for x in w.split(" ") if x and x not in STOP)
    return out


# --- ingredients -------------------------------------------------------------------------

UNITS = {
    "cup", "c", "tablespoon", "tbsp", "tbs", "tb", "teaspoon", "tsp", "ts", "pound", "lb", "ounce", "oz", "gram", "g",
    "kilogram", "kg", "ml", "milliliter", "l", "liter", "litre", "quart", "qt", "pint", "pt", "gallon", "clove",
    "can", "jar", "package", "pkg", "packet", "bag", "box", "bunch", "sprig", "stalk", "head", "slice", "piece",
    "pinch", "dash", "handful", "stick", "container", "bottle", "fl", "inch", "large", "medium", "small", "heaping",
    "level", "scant", "whole", "half",
}
# Words after which the rest is how to prepare it, not what to buy.
PREP_TAIL = re.compile(
    r"\b(to taste|(?:for|to) (?:serving|serve|garnish|the pan|drizzling|frying)|optional|divided|plus more.*|or more.*|"
    r"at room temperature|room temperature|as needed|if needed)\b.*$")
QTY = re.compile(r"^(?:[\d½⅓⅔¼¾⅛⅜⅝⅞⅕⅖⅗⅘⅙⅚/.\-–]+|to|a|an|one|two|three|four|five|six|few|couple)$")
PREP_WORDS = {"chopped", "minced", "diced", "sliced", "grated", "shredded", "shred", "crushed", "peeled", "cubed", "halved",
              "quartered", "torn", "thinly", "finely", "roughly", "coarsely", "packed", "softened", "melted",
              "beaten", "drained", "rinsed", "trimmed", "cooked", "uncooked", "julienned", "freshly", "thin-sliced", "thinly-sliced", "sliced", "seeded", "boneless", "skinless", "raw", "soaked", "heaping"}


# Adjectives that may sit before a comma inside the name ("boneless, skinless chicken breasts").
ADJ_BEFORE_COMMA = {"boneless", "skinless", "bone-in", "skin-on", "thin-sliced", "thinly-sliced", "large", "small",
                    "medium", "ripe", "firm", "plain", "low-sodium", "unsalted", "salted", "seedless", "lean",
                    "extra-firm", "full-fat", "light", "fresh", "frozen", "thin", "thick", "cold", "hot", "warm"}
LEADING = re.compile(r"^(?:(?:the )?(?:juice|zest|drizzle|splash|pinch|dash|squeeze|handful|knob) of )+", re.I)


def _is_amount(tok: str) -> bool:
    t = tok.lower().rstrip(".,")
    if not t:
        return False
    if QTY.match(t) or t in UNITS or norm(t) in UNITS:
        return True
    if "/" in t:  # "cup/68", "1/2"
        return all(p == "" or QTY.match(p) or p in UNITS or norm(p) in UNITS or p.isdigit() for p in t.split("/"))
    return bool(re.match(r"^\d+(?:\.\d+)?(?:g|kg|ml|l|oz|lb|lbs)$", t))


def ingredient_name(line: str, food: str | None = None) -> tuple[str, str]:
    """What to buy and how much, from one ingredient line. ("", "") for blanks."""
    raw = re.sub(r"\s+", " ", str(line or "")).strip()
    if not raw:
        return "", ""
    if food and str(food).strip():
        name = str(food).strip()
        low = raw.lower()
        i = low.find(name.lower())
        if i >= 0:
            return name, raw[:i].strip(" ,")
        toks = raw.split(" ")
        n = 0
        while n < len(toks) and _is_amount(toks[n]):
            n += 1
        return name, " ".join(toks[:n])
    text = re.sub(r"\([^)]*\)", " ", raw)                 # (about 2 cups)
    text = re.sub(r"\s+", " ", text).strip()
    m = re.match(r"^([A-Za-z][A-Za-z0-9 ]{0,24}):\s*(.+)$", text)  # "Spice mix: 2 tbsp paprika"
    if m:
        text = m.group(2)
    text = re.split(r"\s+with\s+", text, maxsplit=1)[0]
    parts = [p.strip() for p in re.split(r"[,;]", text)]
    name_part = parts[0]
    k = 1
    while k < len(parts) and name_part.split(" ")[-1].lower() in ADJ_BEFORE_COMMA:
        name_part = f"{name_part} {parts[k]}"
        k += 1
    text = PREP_TAIL.sub("", name_part.lower()).strip()
    toks = [t for t in text.split(" ") if t]
    amount_toks: list[str] = []
    while toks and _is_amount(toks[0]):
        amount_toks.append(toks.pop(0))
    rest = LEADING.sub("", " ".join(toks)).split(" ")
    toks = [t for t in rest if t]
    while toks and _is_amount(toks[0]):
        amount_toks.append(toks.pop(0))
    if toks and toks[0] == "of":
        toks.pop(0)
    toks = [t for t in toks if t not in PREP_WORDS and t.strip("-") not in PREP_WORDS]
    if len(toks) > 1 and norm(toks[-1]) in {"clove", "head", "stalk", "sprig", "bunch"}:
        toks.pop()
    name = " ".join(toks).strip(" -–.:")
    if not name:
        return raw, ""
    idx = raw.lower().find(name)
    if idx >= 0:
        name = raw[idx:idx + len(name)]
    amount = " ".join(amount_toks)
    return name, amount


# Two words that make a different food than the staple their last word names.
COMPOUNDS = {"peanut butter", "almond butter", "cashew butter", "apple butter", "sweet potato", "coconut milk",
             "almond milk", "oat milk", "soy milk", "cauliflower rice", "rice vinegar", "coconut oil", "sesame oil",
             "cream cheese", "goat cheese", "egg white", "egg yolk", "tomato paste", "tomato sauce", "chicken sausage",
             "bread crumb", "pasta sauce", "rice noodle", "butter lettuce", "rice wine"}


# Always in the kitchen: never put on the Grocery list for a recipe.
BASICS = {"water", "ice", "salt", "kosher salt", "sea salt", "flaky salt", "table salt", "pepper", "black pepper",
          "ground black pepper", "salt and pepper", "salt and black pepper", "kosher salt and black pepper",
          "kosher salt and pepper", "cooking spray", "nonstick spray", "hot water", "cold water", "warm water"}


def is_basic(name: str) -> bool:
    return " ".join(words(name)) in {" ".join(words(b)) for b in BASICS}


def staple_for(name: str, staples: list[dict[str, Any]], line: str = "") -> dict[str, Any] | None:
    """The Grocy staple an ingredient name is, or None. Longest staple name wins.

    The staple's words must all be in the ingredient and end it ("white rice" and "basmati rice"
    are Rice), but not as part of a different food ("cauliflower rice"; "peanut butter" is not
    Butter, and is Peanut butter when that is a staple). Preparation words in the full line count
    too, so "1 cup shredded Mexican cheese" is Shredded cheese.
    """
    want = words(name)
    if not want:
        return None
    w = set(want) | {x for x in words(line) if x in PREP_WORDS or norm(x) in PREP_WORDS}
    best, best_len = None, 0
    for s in staples:
        sw = words(s.get("name", ""))
        if not sw or not set(sw) <= w or len(sw) <= best_len or sw[-1] != want[-1]:
            continue
        pair = " ".join(want[-2:]) if len(want) > 1 else ""
        if pair in COMPOUNDS and pair != " ".join(sw[-2:]):
            continue
        best, best_len = s, len(sw)
    return best


# --- meal plan history -------------------------------------------------------------------

def plan_stats(entries: list[dict[str, Any]], today: str) -> dict[str, dict[str, Any]]:
    """{recipe_id: {times_made, last_made, next_planned}}. Each different day up to today counts once."""
    days: dict[str, set[str]] = {}
    nxt: dict[str, str] = {}
    for e in entries or []:
        rid = str(e.get("recipeId") or (e.get("recipe") or {}).get("id") or "")
        d = str(e.get("date") or "")[:10]
        if not rid or not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
            continue
        if d <= today:
            days.setdefault(rid, set()).add(d)
        elif rid not in nxt or d < nxt[rid]:
            nxt[rid] = d
    out = {}
    for rid in set(days) | set(nxt):
        s = days.get(rid, set())
        out[rid] = {"times_made": len(s), "last_made": max(s) if s else None, "next_planned": nxt.get(rid)}
    return out


# --- Sunday dinner ideas -----------------------------------------------------------------

NOT_DINNER = {"marinade", "dessert", "breakfast", "drink", "side"}
QUICK_TAGS = {"one pot", "sheet pan", "quick", "easy"}
VARIETY_TAGS = {"soup", "chicken", "salad", "sheet pan", "one pot", "beef", "pork", "fish", "pasta", "vegetarian"}
QUICK_MINUTES = 35


def minutes(text: Any) -> int | None:
    """'1 hour 15 minutes' / 'PT1H15M' / '45 min' / 30 -> minutes."""
    if text is None or text == "":
        return None
    if isinstance(text, (int, float)):
        return int(text)
    t = str(text).upper()
    m = re.match(r"^P(?:T)?(?:(\d+)H)?(?:(\d+)M)?$", t)
    if m and (m.group(1) or m.group(2)):
        return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)
    t = t.lower()
    h = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hour)", t)
    mi = re.search(r"(\d+)\s*(?:m|min|minute)", t)
    if h or mi:
        return int(float(h.group(1)) * 60 if h else 0) + int(mi.group(1) if mi else 0)
    if t.strip().isdigit():
        return int(t.strip())
    return None


def is_quick(r: dict[str, Any]) -> bool:
    tags = {t.lower() for t in r.get("tags", [])}
    mins = r.get("minutes")
    return bool(tags & QUICK_TAGS) or (mins is not None and mins <= QUICK_MINUTES)


def spread(days: list[str], count: int) -> list[str]:
    """count days spread over the list (Mon, Wed, Fri rather than Mon, Tue, Wed)."""
    if count >= len(days):
        return list(days)
    step = len(days) / count
    return [days[int(i * step)] for i in range(count)]


def pick_ideas(recipes: list[dict[str, Any]], stats: dict[str, dict[str, Any]], *, today: str,
               free_nights: list[str], busy_nights: set[str], count: int = 3,
               avoid: set[str] | None = None, recent_days: int = 14) -> list[dict[str, Any]]:
    """Dinner ideas for the free nights.

    recipes: [{id, slug, name, tags, minutes, rating}]; stats from plan_stats.
    Never picks a recipe planned for the coming days, made in the last `recent_days`, or in `avoid`.
    Prefers recipes not made for the longest time (never made counts as longest), then rating, and
    keeps variety (not two soups). Busy nights (something on the calendar at dinner time) get quick ones.
    """
    avoid = set(avoid or ())
    t = date.fromisoformat(today)
    cutoff = (t - timedelta(days=recent_days)).isoformat()
    pool = []
    for r in recipes:
        tags = {x.lower() for x in r.get("tags", [])}
        if tags & NOT_DINNER or r["id"] in avoid or r.get("slug") in avoid:
            continue
        s = stats.get(r["id"]) or {}
        if s.get("next_planned"):
            continue
        last = s.get("last_made")
        if last and last > cutoff:
            continue
        pool.append(r)

    def score(r: dict[str, Any]) -> tuple:
        s = stats.get(r["id"]) or {}
        last = s.get("last_made") or "0000-00-00"
        return (last, -(float(r.get("rating") or 0)), r.get("name", "").lower())

    pool.sort(key=score)
    nights = spread(sorted(free_nights), count)
    ideas: list[dict[str, Any]] = []
    used_variety: set[str] = set()
    # Busy nights first, so a quick recipe is still left for them.
    for night in sorted(nights, key=lambda n: (n not in busy_nights, n)):
        want_quick = night in busy_nights
        choice = None
        for strict in (True, False):
            for r in pool:
                if any(i["recipe_id"] == r["id"] for i in ideas):
                    continue
                v = {x.lower() for x in r.get("tags", [])} & VARIETY_TAGS
                if strict and (v & used_variety):
                    continue
                if want_quick and not is_quick(r) and strict:
                    continue
                choice = r
                break
            if choice:
                break
        if not choice:
            continue
        used_variety |= {x.lower() for x in choice.get("tags", [])} & VARIETY_TAGS
        s = stats.get(choice["id"]) or {}
        why = []
        if want_quick:
            why.append("quick, busy night")
        if not s.get("last_made"):
            why.append("not made yet")
        else:
            why.append(f"last made {s['last_made']}")
        ideas.append({"date": night, "recipe_id": choice["id"], "recipe": choice.get("slug"),
                      "name": choice.get("name"), "why": ", ".join(why), "quick": is_quick(choice)})
    ideas.sort(key=lambda i: i["date"])
    return ideas
