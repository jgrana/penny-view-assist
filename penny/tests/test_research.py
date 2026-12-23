"""Tests for penny/research.py and research_logic.py inside a real Home Assistant core (see test_changes.py).

Firecrawl and the AI Task are faked. PENNY_RESEARCH_YAML = penny-ai's ha/penny_research.yaml also tests the scripts.
"""

import asyncio
import os

import pytest
import yaml
from homeassistant.core import SupportsResponse
from homeassistant.setup import async_setup_component
from test_changes import DOMAIN, Entry, _load as load_changes, capture, hass, mock_service  # noqa: F401

import importlib.util
import sys

changes_mod = load_changes()
ROOT = changes_mod.Path(changes_mod.__file__).parent


def _module(name):
    spec = importlib.util.spec_from_file_location(f"va.penny.{name}", ROOT / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


logic = _module("research_logic")
sys.modules["va.penny"].research_logic = logic
mod = _module("research")
KEY = "fc-test-not-real"


class Firecrawl:
    """Answers every search with pages named after the query."""

    def __init__(self):
        self.calls, self.status, self.scrape_status = [], 200, 200

    def post(self, url, **kw):
        self.calls.append((url, kw))
        if url.endswith("/scrape"):
            return self.page(kw["json"]["url"])
        q, n, status = kw["json"]["query"], kw["json"]["limit"], self.status
        text = f"Facts about {q}. " * 20

        class Resp:
            async def __aenter__(self):
                self.status = status
                return self

            async def __aexit__(self, *_):
                return False

            async def json(self, **_):
                return {"success": True, "data": {"web": [
                    {"url": f"https://site{i}.example/{q.replace(' ', '-')}", "title": f"{q} {i}", "description": text, "markdown": text}
                    for i in range(n)]}}

        return Resp()


    def page(self, url):
        status = self.scrape_status

        class Resp:
            async def __aenter__(self):
                if status == 0:
                    raise TimeoutError
                self.status = status
                return self

            async def __aexit__(self, *_):
                return False

            async def json(self, **_):
                filler = "\n\n".join(f"About our history, part {i}. " * 5 for i in range(60))
                return {"data": {"markdown": f"# Store\n{filler}\n\n## Store hours\n\nTuesday\n\n9 AM to 6 PM\n\n{filler}"}}

        return Resp()


@pytest.fixture
async def setup(hass, tmp_path, monkeypatch):  # noqa: F811
    fc = Firecrawl()
    monkeypatch.setattr(mod, "async_get_clientsession", lambda _hass: fc)
    asked = []

    async def ai(call):
        asked.append(call.data)
        name = call.data["task_name"]
        return {"data": {
            "Penny research: plan": {"title": "Best car seats", "queries": "1. car seat reviews\n2. car seat safety"},
            "Penny research: gaps": {"queries": "car seat prices"},
            "Penny research: report": {"answer": "Pick A [1].", "spoken": "I would pick A.", "report": "## Why\n- Safe [2]"},
        }[name]}

    hass.services.async_register("ai_task", "generate_data", ai, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.claude_ai_task", "unknown")
    entry = Entry()
    await mod.async_setup(hass, entry)
    (tmp_path / mod.CONFIG_FILE).write_text(yaml.safe_dump({"firecrawl_api_key": KEY}))
    fc.asked, fc.entry = asked, entry
    yield fc
    for func in entry.unload:
        func()


async def call(hass, **data):  # noqa: F811
    return await hass.services.async_call(DOMAIN, "penny_research", data, blocking=True, return_response=True)


async def settle(hass):  # noqa: F811
    for _ in range(200):
        if hass.states.get(mod.SENSOR).state == "0":
            break
        await asyncio.sleep(0.01)
    await hass.async_block_till_done()


async def test_a_whole_run(hass, setup):  # noqa: F811
    events = capture(hass, "penny_research")
    r = await call(hass, action="start", question="What is the best car seat?", who="John", home="Anytown")
    assert r["started"] is True
    running = hass.states.get(mod.SENSOR)
    assert running.state == "1" and running.attributes["running"][0]["title"] == "What is the best car seat?"
    await settle(hass)
    item = await call(hass, action="read", id=r["id"])
    assert item["status"] == "done" and item["title"] == "Best car seats" and item["who"] == "John"
    assert [s["n"] for s in item["sources"]] == [1, 2] and "home" not in item
    assert [c[1]["json"]["query"] for c in setup.calls] == ["car seat reviews", "car seat safety", "car seat prices"]
    assert {c[0] for c in setup.calls} == {"https://api.firecrawl.dev/v2/search"}
    assert [e.data["status"] for e in events] == ["done"] and events[0].data["spoken"] == "I would pick A."
    state = hass.states.get(mod.SENSOR)
    assert [u["id"] for u in state.attributes["unread"]] == [r["id"]]
    await call(hass, action="opened", id=r["id"])
    assert hass.states.get(mod.SENSOR).attributes["unread"] == []
    assert "report" not in (await call(hass, action="list"))["items"][0]
    assert (await call(hass, action="read", topic="the car seat one"))["id"] == r["id"]
    assert "error" in await call(hass, action="read", topic="volcanoes")
    await call(hass, action="delete", id=r["id"])
    assert (await call(hass, action="list"))["items"] == []


async def test_the_key_stays_put(hass, setup, tmp_path, caplog):  # noqa: F811
    await call(hass, action="search", query="hardware store hours")
    assert setup.calls[0][1]["headers"]["Authorization"] == f"Bearer {KEY}"
    r = await call(hass, action="start", question="Something")
    await settle(hass)
    assert KEY not in caplog.text and KEY not in str(await call(hass, action="read", id=r["id"]))
    assert KEY not in str(setup.asked)


async def test_quick_answers(hass, setup):  # noqa: F811
    r = await call(hass, action="search", query="hardware store hours", recent=True)
    assert len(r["results"]) == 5 and setup.calls[0][1]["json"]["tbs"] == "qdr:w"
    assert "scrapeOptions" not in setup.calls[0][1]["json"] and r["now"]
    assert [bool(x.get("page")) for x in r["results"]] == [True] * 3 + [False] * 2
    page = r["results"][0]["page"]
    assert "Store hours\nTuesday\n9 AM to 6 PM" in page and len(page) <= 1900


@pytest.mark.parametrize("status", [0, 500])
async def test_quick_answers_without_the_pages(hass, setup, status):  # noqa: F811
    setup.scrape_status = status
    r = await call(hass, action="search", query="hardware store hours")
    assert len(r["results"]) == 5 and not any("page" in x for x in r["results"])


@pytest.mark.parametrize(("status", "words"), [(401, "key is not right"), (402, "out of credits"), (500, "had a problem")])
async def test_firecrawl_problems_are_said_plainly(hass, setup, status, words):  # noqa: F811
    setup.status = status
    assert words in (await call(hass, action="search", query="x"))["error"]
    events = capture(hass, "penny_research")
    r = await call(hass, action="start", question="Best car seat")
    await settle(hass)
    item = await call(hass, action="read", id=r["id"])
    assert item["status"] == "failed" and words in item["error"] and events[0].data["status"] == "failed"
    setup.status = 200
    await call(hass, action="retry", id=r["id"])
    await settle(hass)
    assert (await call(hass, action="read", id=r["id"]))["status"] == "done"


async def test_without_a_key_nothing_starts(hass, setup, tmp_path):  # noqa: F811
    (tmp_path / mod.CONFIG_FILE).write_text(mod.DEFAULT_CONFIG)
    assert "not set up" in (await call(hass, action="start", question="x"))["error"]
    assert "not set up" in (await call(hass, action="search", query="x"))["error"]
    assert setup.calls == []


async def test_limits(hass, setup, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mod, "RESEARCH_PER_DAY", 1)
    monkeypatch.setattr(mod, "SEARCHES_PER_DAY", 1)
    assert (await call(hass, action="start", question="One"))["started"]
    assert (await call(hass, action="start", question="one"))["note"].startswith("Already")
    assert not (await call(hass, action="start", question="Two"))["started"]
    await call(hass, action="search", query="a")
    assert "one day" in (await call(hass, action="search", query="b"))["error"]
    await settle(hass)


async def test_a_restart_picks_the_run_up_again(hass, setup):  # noqa: F811
    r = await call(hass, action="start", question="Best car seat")
    await settle(hass)
    research = hass.data["view_assist_penny_research"]
    research.items[0].update(status="reading", tries=1)
    await research.save()
    for func in setup.entry.unload:
        func()
    setup.entry.unload.clear()
    await mod.async_setup(hass, setup.entry)
    await hass.async_block_till_done()
    await settle(hass)
    assert (await call(hass, action="read", id=r["id"]))["status"] == "done"


def test_logic():
    assert logic.parse_queries('1. "best seats"\n- best seats\n* cost\nnone') == ["best seats", "cost"]
    pages = []
    long = "word " * 50
    logic.add_pages(pages, [{"url": "https://www.a.com/x/", "markdown": long}, {"url": "https://a.com/x", "markdown": long},
                            {"url": "https://m.facebook.com/x", "markdown": long}, {"url": "javascript:alert(1)", "markdown": long},
                            {"url": "https://b.com", "markdown": "short"}])
    assert [p["url"] for p in pages] == ["https://www.a.com/x/"]
    assert logic.clean_page("![i](http://x/y.png) See [this](http://z) now") == "See this now"
    assert [s["n"] for s in logic.cited("a [1, 3] b [9]", [{"title": "t", "url": "u"}] * 3)] == [1, 3]


def test_pictures():
    ok = "https://cdn.a.com/curry.jpg?w=1200"
    assert logic.picture({"ogImage": ok}) == ok and logic.picture({"og:image": [ok]}) == ok
    for bad in (None, {}, {"ogImage": "http://a.com/x.jpg"}, {"ogImage": "javascript:alert(1)"}, {"ogImage": "https://a.com/site-logo.png"},
                {"ogImage": "https://a.com/x.svg"}, {"ogImage": "https://a.com/x.jpg') url('y"}, {"ogImage": "https://[bad"}):
        assert logic.picture(bad) == ""
    text, pages = "word " * 50, []
    logic.add_pages(pages, [{"url": f"https://a.com/{i}", "markdown": text, "metadata": {"ogImage": u}} for i, u in enumerate([ok, ok, ""])])
    assert [s.get("image") for s in logic.cited("a [1] b [2]", pages)] == [ok, None]


def test_changelog_titles():
    t = changes_mod.tidy_title
    assert t("Penny 1.74.0-penny.31: the Next event says when first") == ("penny.31", "The Next event says when first")
    assert t("Popups in the wall's navy colors (2026.7.0-penny.32)\n\nbody") == ("penny.32", "Popups in the wall's navy colors")
    assert t("fix: storage health no longer reports") == ("", "Storage health no longer reports")
    rows = changes_mod.log_rows("jgrana/penny-beacon", [{"sha": "a" * 40, "parents": [1, 2], "commit": {"message": "Merge"}},
                                                        {"sha": "b" * 40, "parents": [1], "commit": {"message": "New", "author": {"date": "d"}}}])
    assert [(r["app"], r["sha"], r["title"]) for r in rows] == [("Wall screen", "bbbbbbb", "New")]


async def test_changelog_survives_github_trouble(hass, monkeypatch, tmp_path):  # noqa: F811
    from test_changes import Web

    web = Web()
    monkeypatch.setattr(changes_mod, "async_get_clientsession", lambda _hass: web)
    for repo in changes_mod.LOG_REPOS:
        web.answer(f"https://api.github.com/repos/{repo}/commits?author={changes_mod.LOG_AUTHOR}&per_page=60",
                   [{"sha": "c" * 40, "commit": {"message": f"From {repo}", "author": {"date": repo}}}],
                   status=403 if repo.endswith("kiosk") else 200)
    entry = Entry()
    await changes_mod.async_setup(hass, entry)

    async def log():
        return await hass.services.async_call(DOMAIN, "penny_change", {"action": "log"}, blocking=True, return_response=True)

    first = await log()
    assert len(first["changes"]) == 3 and first["missing"] == ["Screen and voice apps"] and first["requests"] == []
    before = len(web.calls)
    await log()
    assert len(web.calls) == before + 1  # only the one that failed is asked again
    assert hass.states.get("sensor.penny_changes").state == "0"
    for func in entry.unload:
        func()


@pytest.mark.skipif("PENNY_RESEARCH_YAML" not in os.environ, reason="needs penny-ai's YAML")
async def test_scripts_and_news(hass, setup):  # noqa: F811
    conf = yaml.safe_load(open(os.environ["PENNY_RESEARCH_YAML"]))
    said = mock_service(hass, "assist_satellite", "announce")
    opened = capture(hass, "penny_open")
    hass.states.async_set("schedule.penny_night", "off")
    hass.states.async_set("sensor.penny_speaker", "Steph")
    hass.states.async_set("assist_satellite.penny_assist_satellite", "idle")
    assert await async_setup_component(hass, "script", {"script": conf["script"]})
    assert await async_setup_component(hass, "automation", {"automation": conf["automation"]})
    await hass.async_block_till_done()

    async def run(name, **data):
        return await hass.services.async_call("script", name, data, blocking=True, return_response=True)

    assert len((await run("penny_web_search", query="store hours"))["results"]) == 5
    r = await run("penny_research_start", question="Best car seat")
    assert r["started"]
    await settle(hass)
    for _ in range(50):
        await asyncio.sleep(0.01)
        await hass.async_block_till_done()
    assert [e.data["view"] for e in opened] == ["research"] and opened[0].data["id"] == r["id"]
    assert "I would pick A." in said[0].data["message"]
    assert (await run("penny_research_read", topic="car seat"))["who"] == "Steph"
    # At night: nothing is said or opened.
    hass.states.async_set("schedule.penny_night", "on")
    await run("penny_research_start", question="Best stroller")
    await settle(hass)
    await asyncio.sleep(0.1)
    await hass.async_block_till_done()
    assert len(said) == 1 and len([e for e in opened if e.data["view"] == "research"]) == 2  # the second is the read script
