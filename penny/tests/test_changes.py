"""Tests for penny/changes.py, run inside a real Home Assistant core.

    pip install homeassistant pytest pytest-asyncio hassil home-assistant-intents gazetteer-matcher   # Python 3.14
    pytest -c penny/tests/pytest.ini penny/tests

Only GitHub and the Claude endpoint are faked. Set PENNY_CHANGES_YAML to penny-ai's
ha/penny_changes.yaml to also test the real scripts and the notification automation.
"""

import importlib.util
import os
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from homeassistant import bootstrap, loader
from homeassistant.components.conversation.chat_log import AssistantContent, UserContent, async_get_chat_log
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import Context, CoreState, HomeAssistant, callback
from homeassistant.helpers import chat_session
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

ROOT = Path(__file__).parents[2] / "custom_components" / "view_assist"
URL = "https://api.anthropic.com/v1/claude_code/routines/trig_test/fire"
TOKEN = "test-token-not-real"
SESSION = "https://claude.ai/code/session_test"
BEACON = "https://api.github.com/repos/jgrana/penny-beacon/pulls?state=all&sort=created&direction=desc&per_page=50"
VIEW = BEACON.replace("penny-beacon", "penny-view-assist")
DOMAIN = "view_assist"


def _load():
    """Load changes.py without View Assist's own (much larger) package setup."""
    for name, path in (("va", ROOT), ("va.penny", ROOT / "penny")):
        pkg = types.ModuleType(name)
        pkg.__path__ = [str(path)]
        sys.modules[name] = pkg
    const = types.ModuleType("va.const")
    const.DOMAIN = DOMAIN
    sys.modules["va.const"] = const
    spec = importlib.util.spec_from_file_location("va.penny.changes", ROOT / "penny" / "changes.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


mod = _load()


class Web:
    """Stands in for the shared web client: canned answers by address, and a record of every call."""

    def __init__(self):
        self.calls, self.answers = [], {}

    def answer(self, url, body=None, status=200, exc=None):
        self.answers[url] = (body, status, exc)

    def _request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        body, status, exc = self.answers[url]
        if exc:
            raise exc

        class Resp:
            async def __aenter__(self):
                self.status = status
                return self

            async def __aexit__(self, *_):
                return False

            async def json(self, **_):
                return body

            def raise_for_status(self):
                if status >= 400:
                    raise mod.aiohttp.ClientError(status)

        return Resp()

    def post(self, url, **kw):
        return self._request("POST", url, **kw)

    def get(self, url, **kw):
        return self._request("GET", url, **kw)

    @property
    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


@pytest.fixture
async def hass(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    hass.set_state(CoreState.running)
    yield hass
    await hass.async_stop(force=True)


@pytest.fixture
def web(monkeypatch):
    web = Web()
    monkeypatch.setattr(mod, "async_get_clientsession", lambda _hass: web)
    return web


def capture(hass, event):
    events = []
    hass.bus.async_listen(event, callback(lambda e: events.append(e)))
    return events


def mock_service(hass, domain, name):
    calls = []
    hass.services.async_register(domain, name, callback(lambda c: calls.append(c)))
    return calls


class Entry:
    def __init__(self):
        self.unload = []

    def async_on_unload(self, func):
        self.unload.append(func)


@pytest.fixture
async def changes(hass, tmp_path, web):
    entry = Entry()
    await mod.async_setup(hass, entry)
    (tmp_path / mod.CONFIG_FILE).write_text(yaml.safe_dump({"url": URL, "token": TOKEN}))
    yield hass.data["view_assist_penny_changes"]
    for func in entry.unload:
        func()


async def call(hass, **data):
    return await hass.services.async_call(DOMAIN, "penny_change", data, blocking=True, return_response=True)


class Talk:
    """One conversation with Penny; each say() is a new turn in the real chat log."""

    def __init__(self, hass, cid=None):
        self.hass, self.cid = hass, cid

    async def say(self, text, func):
        with chat_session.async_get_chat_session(self.hass, self.cid, context=Context()) as session:
            self.cid = session.conversation_id
            with async_get_chat_log(self.hass, session) as log:
                log.async_add_user_content(UserContent(content=text))
                result = await func()
                log.async_add_assistant_content_without_tools(AssistantContent(agent_id="test", content="ok"))
        return result


async def sent_request(hass, web):
    web.answer(URL, {"type": "routine_fire", "claude_code_session_url": SESSION})
    talk = Talk(hass)
    draft = await talk.say("make the clock bigger", lambda: call(hass, action="draft", request="Make the clock bigger"))
    return await talk.say("yes", lambda: call(hass, action="send", id=draft["id"]))


def pull(rid, repo="jgrana/penny-beacon", **extra):
    return {"head": {"repo": {"full_name": repo}}, "body": f"Bigger clock.\n\nPenny-Request: {rid}\n", "state": "open",
            "title": "Bigger clock", "html_url": f"https://github.com/{repo}/pull/9", "merged_at": None, **extra}


async def test_nothing_is_sent_before_an_answer(hass, changes, web):
    web.answer(URL, {})

    async def draft_and_send():
        d = await call(hass, action="draft", request="Make the clock bigger")
        return await call(hass, action="send", id=d["id"])

    result = await Talk(hass).say("make the clock bigger", draft_and_send)
    assert result["sent"] is False and "wait for the answer" in result["error"]
    assert len(web.posts) == 0


@pytest.mark.parametrize("answer", ["no", "No, never mind", "cancel that", "wait, not that", "don't send it"])
async def test_no_means_no(hass, changes, web, answer):
    web.answer(URL, {})
    talk = Talk(hass)
    d = await talk.say("bigger clock", lambda: call(hass, action="draft", request="Bigger clock"))
    assert (await talk.say(answer, lambda: call(hass, action="send", id=d["id"])))["sent"] is False
    assert len(web.posts) == 0


async def test_yes_sends_once(hass, changes, web, caplog):
    events = capture(hass, "penny_change")
    result = await sent_request(hass, web)
    await hass.async_block_till_done()
    assert result["sent"] is True
    (_, url, kw), = web.posts
    assert url == URL and kw["headers"]["Authorization"] == f"Bearer {TOKEN}" and kw["allow_redirects"] is False
    assert kw["json"] == {"text": f"Request id: {result['id']}\nRequest: Make the clock bigger"}
    assert [e.data["status"] for e in events] == ["started"] and events[0].data["session"] == SESSION
    again = await Talk(hass).say("yes", lambda: call(hass, action="send", id=result["id"]))
    assert again["sent"] is False and len(web.posts) == 1
    assert TOKEN not in caplog.text


async def test_not_outside_a_conversation(hass, changes, web):
    assert "only work while talking" in (await call(hass, action="draft", request="x"))["error"]
    assert "requests" in await call(hass, action="status")


@pytest.mark.parametrize("url", ["", "https://evil.example/v1/claude_code/routines/x/fire",
                                 "http://api.anthropic.com/v1/claude_code/routines/x/fire",
                                 "https://api.anthropic.com.evil.example/v1/claude_code/routines/x/fire"])
async def test_token_only_goes_to_anthropic(hass, changes, tmp_path, url):
    (tmp_path / mod.CONFIG_FILE).write_text(yaml.safe_dump({"url": url, "token": TOKEN}))
    r = await Talk(hass).say("x", lambda: call(hass, action="draft", request="x"))
    assert "not set up" in r["error"]


async def test_broken_config_does_not_log_the_token(hass, changes, tmp_path, caplog):
    (tmp_path / mod.CONFIG_FILE).write_text(f'url: "{URL}"\ntoken: "{TOKEN}\n  bad: [')
    r = await Talk(hass).say("x", lambda: call(hass, action="draft", request="x"))
    assert "not set up" in r["error"] and TOKEN not in caplog.text


@pytest.mark.parametrize("status", [400, 401, 429, 500])
async def test_refused_by_the_service(hass, changes, web, status):
    web.answer(URL, {}, status)
    talk = Talk(hass)
    d = await talk.say("x", lambda: call(hass, action="draft", request="x"))
    r = await talk.say("yes", lambda: call(hass, action="send", id=d["id"]))
    assert r["sent"] is False and changes.requests == [] and len(web.posts) == 1


async def test_timeout_is_not_reported_as_sent_or_retried(hass, changes, web):
    web.answer(URL, exc=TimeoutError())
    talk = Talk(hass)
    d = await talk.say("x", lambda: call(hass, action="draft", request="x"))
    r = await talk.say("yes", lambda: call(hass, action="send", id=d["id"]))
    assert r["sent"] == "unknown" and len(changes.requests) == 1 and len(web.posts) == 1


async def test_daily_limit(hass, changes, web):
    now = dt_util.utcnow().isoformat()
    changes.requests = [{"id": str(i), "request": "x", "at": now, "status": "merged", "prs": {}} for i in range(mod.PER_DAY)]
    assert "in a day" in (await sent_request(hass, web))["error"]


async def test_pull_request_ready_then_merged(hass, changes, web):
    rid = (await sent_request(hass, web))["id"]
    events = capture(hass, "penny_change")
    web.answer(BEACON, [pull(rid)])
    web.answer(VIEW, status=503)  # one repo down: still one "ready", not one per poll
    await changes.poll()
    await changes.poll()
    await hass.async_block_till_done()
    assert [e.data["status"] for e in events] == ["ready"]
    web.answer(BEACON, [pull(rid, state="closed", merged_at="2026-12-21T00:00:00Z")])
    web.answer(VIEW, [])
    await changes.poll()
    await changes.poll()
    await hass.async_block_till_done()
    assert [e.data["status"] for e in events] == ["ready", "merged"]


async def test_a_strangers_fork_does_not_count(hass, changes, web):
    rid = (await sent_request(hass, web))["id"]
    fork = pull(rid)
    fork["head"] = {"repo": {"full_name": "someone/penny-beacon"}}
    assert mod.pr_for(rid, "jgrana/penny-beacon", [fork]) is None
    assert mod.pr_for("pc-other", "jgrana/penny-beacon", [pull(rid)]) is None


async def test_no_pull_request_after_a_day(hass, changes, web):
    await sent_request(hass, web)
    changes.requests[0]["at"] = (dt_util.utcnow() - timedelta(hours=25)).isoformat()
    events = capture(hass, "penny_change")
    web.answer(BEACON, status=503)
    web.answer(VIEW, [])
    await changes.poll()
    await hass.async_block_till_done()
    assert events == []  # GitHub was down, so we can't say that
    web.answer(BEACON, [])
    web.answer(VIEW, [])
    await changes.poll()
    await hass.async_block_till_done()
    assert [e.data["status"] for e in events] == ["no_pr"]


async def test_requests_survive_a_restart(hass, changes, web):
    rid = (await sent_request(hass, web))["id"]
    fresh = mod.Changes(hass)
    await fresh.load()
    assert [r["id"] for r in fresh.requests] == [rid]


@pytest.mark.skipif("PENNY_CHANGES_YAML" not in os.environ, reason="PENNY_CHANGES_YAML not set")
async def test_the_real_scripts_and_automation(hass, changes, web):
    ha = yaml.safe_load(Path(os.environ["PENNY_CHANGES_YAML"]).read_text())
    assert await async_setup_component(hass, "script", {"script": ha["script"]})
    assert await async_setup_component(hass, "automation", {"automation": ha["automation"]})
    notify = next(a["action"] for a in ha["automation"][0]["actions"] if a.get("action", "").startswith("notify."))
    phone = mock_service(hass, *notify.split("."))
    note = mock_service(hass, "persistent_notification", "create")
    web.answer(URL, {"claude_code_session_url": SESSION})

    async def script(name, **data):
        return await hass.services.async_call("script", name, data, blocking=True, return_response=True)

    talk = Talk(hass)
    d = await talk.say("bigger clock", lambda: script("penny_change_draft", request="Bigger clock"))
    r = await talk.say("yes please", lambda: script("penny_change_send", id=d["id"]))
    assert r["sent"] is True
    assert (await script("penny_change_status"))["requests"][0]["status"] == "started"
    for extra, title in ({}, "Penny change ready to approve"), ({"merged_at": "x", "state": "closed"}, "Penny change approved"):
        web.answer(BEACON, [pull(d["id"], **extra)])
        web.answer(VIEW, [])
        await changes.poll()
        await hass.async_block_till_done()
        assert note[-1].data["title"] == title and phone[-1].data["title"] == title
        assert phone[-1].data["data"]["url"] == "https://github.com/jgrana/penny-beacon/pull/9"
        print(phone[-1].data["message"])
    assert len(note) == 2
