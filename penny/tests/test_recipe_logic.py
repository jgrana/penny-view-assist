"""Tests for penny/recipe_logic.py (no Home Assistant needed): python3 -m pytest penny/tests/test_recipe_logic.py"""

import importlib.util
import pathlib

_path = pathlib.Path(__file__).parents[2] / "custom_components/view_assist/penny/recipe_logic.py"
_spec = importlib.util.spec_from_file_location("recipe_logic", _path)
L = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(L)

# The family's Grocy staples (food ones), 2026-12-21.
STAPLES = [{"name": n, "amount": 1, "low": False} for n in (
    "Chicken breasts", "Frozen vegetables", "Butter", "Eggs", "Milk", "Shredded cheese", "Yogurt", "Bananas",
    "Bread", "Canned tomatoes", "Cereal", "Chicken broth", "Coffee", "Olive oil", "Pasta", "Peanut butter", "Rice")]


def name(line):
    return L.ingredient_name(line)[0].lower()


def staple(line):
    s = L.staple_for(L.ingredient_name(line)[0], STAPLES, line)
    return s["name"] if s else None


def test_names_from_real_lines():
    assert L.ingredient_name("3 tablespoons olive oil") == ("olive oil", "3 tablespoons")
    assert name("½ cup/68 grams white sesame seeds") == "white sesame seeds"
    assert name("4 thin-sliced boneless, skinless chicken breasts (1¼ to 1½ pounds), see Tip") == "chicken breasts"
    assert name("1 (14 oz) can full-fat coconut milk, plus 1 can of water") == "full-fat coconut milk"
    assert name("1 lb 93/7 ground beef") == "ground beef"
    assert name("1 small can (about 4 oz) diced green chilies") == "green chilies"
    assert name("juice of 1 lemon") == "lemon"
    assert name("drizzle of olive oil") == "olive oil"
    assert name("Spice mix: 2 tbsp smoked paprika") == "smoked paprika"
    assert name("4 to 5 carrots, freshly grated") == "carrots"
    assert name("1 garlic clove, finely grated") == "garlic"
    assert name("1 1/2 heads iceberg lettuce, thinly sliced") == "iceberg lettuce"
    assert name("6 cups vegetable broth, divided") == "vegetable broth"
    assert name("salt to taste") == "salt"
    assert name("Marinade 1: Bachan's Japanese BBQ sauce with a generous squirt of Dijon mustard") == "bachan's japanese bbq sauce"
    assert name("1 tbsp freshly grated ginger") == "ginger"
    assert name("Green onions and toasted sesame seeds to garnish (optional)") == "green onions and toasted sesame seeds"
    assert L.ingredient_name("") == ("", "")
    assert L.ingredient_name("2 cups rice", "Jasmine rice") == ("Jasmine rice", "2 cups")


def test_staples():
    assert staple("1 cup white rice") == "Rice"
    assert staple("2 cups basmati rice, rinsed") == "Rice"
    assert staple("2 cups frozen cauliflower rice") is None
    assert staple("1 1/2 cups chicken broth") == "Chicken broth"
    assert staple("6 cups vegetable broth, divided") is None
    assert staple("4 thinly sliced chicken breasts") == "Chicken breasts"
    assert staple("3 tablespoons olive oil") == "Olive oil"
    assert staple("1/3 cup extra virgin olive oil") == "Olive oil"
    assert staple("2 tbsp toasted sesame oil") is None
    assert staple("1 (14 oz) can full-fat coconut milk") is None
    assert staple("1 large egg white") is None
    assert staple("2 large eggs") == "Eggs"
    assert staple("1/2 cup tahini") is None
    assert staple("2 tbsp unsalted butter") == "Butter"
    assert staple("2 tbsp peanut butter") == "Peanut butter"
    assert staple("1 cup shredded cheese") == "Shredded cheese"
    assert staple("1/2 cup shredded Mexican cheese") == "Shredded cheese"
    assert staple("1/2 cup crumbled feta cheese") is None


def test_basics():
    for line in ("4 cups water", "Kosher salt (such as Diamond Crystal) and black pepper", "salt to taste", "Black pepper"):
        assert L.is_basic(L.ingredient_name(line)[0]), line
    assert not L.is_basic("smoked paprika")


def test_plan_stats():
    s = L.plan_stats([
        {"recipeId": "a", "date": "2026-12-10"}, {"recipeId": "a", "date": "2026-12-10"},
        {"recipe": {"id": "a"}, "date": "2026-12-14"}, {"recipeId": "a", "date": "2026-12-24"},
        {"recipeId": "b", "date": "2026-12-22"}, {"title": "Leftovers", "date": "2026-12-12"},
    ], "2026-12-21")
    assert s["a"] == {"times_made": 2, "last_made": "2026-12-14", "next_planned": "2026-12-24"}
    assert s["b"] == {"times_made": 0, "last_made": None, "next_planned": "2026-12-22"}


def test_minutes():
    assert L.minutes("1 hour 15 minutes") == 75
    assert L.minutes("PT45M") == 45
    assert L.minutes("30 min") == 30
    assert L.minutes(None) is None
    assert L.minutes("") is None


R = [
    {"id": "soup1", "slug": "soup-1", "name": "Soup One", "tags": ["Soup"]},
    {"id": "soup2", "slug": "soup-2", "name": "Soup Two", "tags": ["Soup"]},
    {"id": "sheet", "slug": "sheet", "name": "Sheet Pan", "tags": ["Sheet pan", "Chicken"]},
    {"id": "salad", "slug": "salad", "name": "Salad", "tags": ["Salad"]},
    {"id": "mar", "slug": "mar", "name": "Marinades", "tags": ["Marinade", "Chicken"]},
    {"id": "recent", "slug": "recent", "name": "Recent", "tags": ["Beef"]},
    {"id": "planned", "slug": "planned", "name": "Planned", "tags": ["Pork"]},
]
WEEK = ["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28"]


def test_ideas_rules():
    stats = {"recent": {"times_made": 1, "last_made": "2026-12-18", "next_planned": None},
             "planned": {"times_made": 0, "last_made": None, "next_planned": "2026-12-23"},
             "soup1": {"times_made": 3, "last_made": "2026-10-01", "next_planned": None}}
    ideas = L.pick_ideas(R, stats, today="2026-12-21", free_nights=WEEK, busy_nights={"2026-12-24"}, count=3)
    ids = [i["recipe_id"] for i in ideas]
    assert len(ideas) == 3
    assert "mar" not in ids and "recent" not in ids and "planned" not in ids
    assert not ({"soup1", "soup2"} <= set(ids))           # variety: one soup
    busy = next(i for i in ideas if i["date"] == "2026-12-24")
    assert busy["quick"] and "busy" in busy["why"]       # sheet pan on the busy night
    assert [i["date"] for i in ideas] == sorted(i["date"] for i in ideas)


def test_ideas_spread_and_avoid():
    assert L.spread(WEEK, 3) == ["2026-12-22", "2026-12-24", "2026-12-26"]
    one = L.pick_ideas(R, {}, today="2026-12-21", free_nights=["2026-12-22"], busy_nights=set(), count=1,
                       avoid={"salad", "sheet", "soup1"})
    assert [i["recipe_id"] for i in one] in (["soup2"], ["recent"], ["planned"])
    assert L.pick_ideas(R, {}, today="2026-12-21", free_nights=[], busy_nights=set()) == []
