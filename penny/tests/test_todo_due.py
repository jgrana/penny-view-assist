"""penny/todo_due.py in a real Home Assistant core, with its own Local To-do list."""

import datetime as dt
import importlib.util
import logging
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant import bootstrap, loader
from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature as F
from homeassistant.components.todo.const import DATA_COMPONENT
from homeassistant.components.todo.intent import async_setup_intents
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import Context, CoreState, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import intent, llm
from homeassistant.helpers.entity_component import EntityComponent
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

ROOT = Path(__file__).parents[2] / "custom_components" / "view_assist"
for name, path in (("vat", ROOT), ("vat.penny", ROOT / "penny")):
    pkg = types.ModuleType(name)
    pkg.__path__ = [str(path)]
    sys.modules[name] = pkg
sys.modules["vat.const"] = types.ModuleType("vat.const")
sys.modules["vat.const"].DOMAIN = "view_assist"
spec = importlib.util.spec_from_file_location("vat.penny.todo_due", ROOT / "penny" / "todo_due.py")
td = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = td
spec.loader.exec_module(td)

WED = dt.date(2027, 1, 6)


@pytest.mark.parametrize(("said", "name", "day"), [
    ("call the plumber tomorrow", "call the plumber", "2027-01-07"),
    ("call the plumber by Friday", "call the plumber", "2027-01-08"),
    ("call the plumber, due on friday.", "call the plumber", "2027-01-08"),
    ("water the plants on Wednesday", "water the plants", "2027-01-06"),
    ("water the plants next Friday", "water the plants", "2027-01-15"),
    ("pay the bill by January 20th", "pay the bill", "2027-01-20"),
    ("pay the bill January 2", "pay the bill", "2028-01-02"),
    ("plan dinner for Friday", "plan dinner for Friday", None),
    ("take out the bins every Monday", "take out the bins every Monday", None),
    ("buy the Friday paper", "buy the Friday paper", None),
    ("tomorrow", "tomorrow", None),
    ("pay the bill February 30", "pay the bill February 30", None),
])
def test_the_day_at_the_end(said, name, day):
    assert td.split_day(said, WED) == (name, dt.date.fromisoformat(day) if day else None)


def test_what_claude_gives():
    now = dt.datetime(2027, 1, 6, 12, tzinfo=dt.UTC)
    assert td.parse_due("2027-01-08", now) == dt.date(2027, 1, 8)
    assert td.parse_due("2027-01-06 15:00", now) == now.replace(hour=15)
    assert td.parse_due("none", now) is None
    for bad in ("2027-01-05", "Friday"):
        with pytest.raises(td.BadDue):
            td.parse_due(bad, now)
    assert td.spoken(now.replace(hour=15), WED) == "today at 3 PM"
    assert td.spoken(dt.date(2027, 1, 8), WED) == "Friday, January 8"


class Chores(TodoListEntity):
    _attr_should_poll = False

    def __init__(self, entity_id, name, features):
        self.entity_id, self._attr_name = entity_id, name
        self._attr_supported_features = features
        self._attr_todo_items = []

    async def async_create_todo_item(self, item):
        item.uid = str(len(self._attr_todo_items))
        self._attr_todo_items = [*self._attr_todo_items, item]

    async def async_update_todo_item(self, item):
        self._attr_todo_items = [item if i.uid == item.uid else i for i in self._attr_todo_items]


@pytest.fixture
async def home(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = ConfigEntries(hass, {})
    loader.async_setup(hass)
    await bootstrap.async_load_base_functionality(hass)
    assert await async_setup_component(hass, "homeassistant", {})
    # The to-do integration without its web pages, which need the whole http server.
    hass.data[DATA_COMPONENT] = EntityComponent(logging.getLogger(__name__), "todo", hass)
    await async_setup_intents(hass)
    full = F.CREATE_TODO_ITEM | F.UPDATE_TODO_ITEM | F.SET_DUE_DATE_ON_ITEM | F.SET_DUE_DATETIME_ON_ITEM
    tasks, shop = Chores("todo.tasks", "Tasks", full), Chores("todo.shopping_list", "Shopping list", full)
    await hass.data[DATA_COMPONENT].async_add_entities([tasks, shop])
    unload = []
    hass.set_state(CoreState.running)
    original = hass.data[intent.DATA_KEY][td.INTENT]
    td.async_setup(hass, SimpleNamespace(async_on_unload=unload.append))
    yield SimpleNamespace(hass=hass, tasks=tasks, shop=shop, unload=unload, original=original)
    await hass.async_stop(force=True)


async def tool(home, **args):
    context = llm.LLMContext(platform="test", context=Context(), language="en", assistant=None, device_id=None)
    handler = home.hass.data[intent.DATA_KEY][td.INTENT]
    return await llm.IntentTool("todo__HassListAddItem", handler).async_call(
        home.hass, llm.ToolInput(tool_name="todo__HassListAddItem", tool_args=args), context)


async def test_claude_adds_with_a_day_and_changes_it(home):
    tomorrow = dt_util.now().date() + dt.timedelta(days=1)
    await tool(home, item="call the plumber", name="Tasks", due=tomorrow.isoformat())
    assert [(i.summary, i.due) for i in home.tasks.todo_items] == [("Call the plumber", tomorrow)]
    later = tomorrow + dt.timedelta(days=10)
    await tool(home, item="Call the plumber", name="Tasks", due=later.isoformat())
    assert [(i.summary, i.due) for i in home.tasks.todo_items] == [("Call the plumber", later)]
    await tool(home, item="Call the plumber", name="Tasks", due="none")
    assert [(i.summary, i.due) for i in home.tasks.todo_items] == [("Call the plumber", None)]
    with pytest.raises(intent.IntentHandleError):
        await tool(home, item="x", name="Tasks", due="2020-01-01")
    assert len(home.tasks.todo_items) == 1


async def test_claude_is_told_about_due(home):
    handler = home.hass.data[intent.DATA_KEY][td.INTENT]
    made = llm.IntentTool("x", handler)
    assert "due" in {str(k) for k in made.parameters.schema}
    assert "already on the list" in made.description


async def test_a_day_in_the_words(home):
    tomorrow = dt_util.now().date() + dt.timedelta(days=1)
    await tool(home, item="call the plumber tomorrow", name="Tasks")
    assert [(i.summary, i.due) for i in home.tasks.todo_items] == [("Call the plumber", tomorrow)]
    await tool(home, item="cake for tomorrow", name="Shopping list")
    await tool(home, item="milk tomorrow", name="Shopping list")
    assert [(i.summary, i.due) for i in home.shop.todo_items] == [("Cake for tomorrow", None), ("Milk tomorrow", None)]


async def test_the_service_and_taking_it_away_again(home):
    home.tasks._attr_todo_items = [TodoItem(summary="Old", uid="o", status=TodoItemStatus.COMPLETED)]
    call = home.hass.services.async_call
    out = await call("view_assist", "penny_todo", {"list": "todo.tasks", "item": "old tomorrow"}, blocking=True, return_response=True)
    assert out["say"] == "Added Old, due tomorrow."  # a finished one isn't touched
    assert len(home.tasks.todo_items) == 2
    with pytest.raises(ServiceValidationError):
        await call("view_assist", "penny_todo", {"list": "todo.gone", "item": "x"}, blocking=True, return_response=True)
    for off in home.unload:
        off()
    assert home.hass.data[intent.DATA_KEY][td.INTENT] is home.original
