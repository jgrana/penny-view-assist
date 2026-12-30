"""Tests for penny/assistant.py, run inside a real Home Assistant core. Setup: see test_changes.py.

Only the phone, the voice and the Claude endpoint are faked. Set PENNY_ASSISTANT_YAML to a file with the two
scripts to also test those.
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest
import yaml
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from test_changes import DOMAIN, ROOT, SESSION, TOKEN, URL, Entry, Talk, Web, hass  # noqa: F401 - hass is a fixture


def _load(name):
    spec = importlib.util.spec_from_file_location(f"va.penny.{name}", ROOT / "penny" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


voice = _load("voice")
mod = _load("assistant")
OWNER = voice.VoiceRun(available=True, person=voice.Person("owner", "Owner", ()), best="owner")
OTHER = voice.VoiceRun(available=True, person=voice.Person("other", "Other", ()), best="other")
UNKNOWN = voice.VoiceRun(available=True, best="owner", reason="below threshold")
GUEST = voice.VoiceRun(available=True, best="other", reason="below threshold")
SHORT = voice.VoiceRun(available=True, reason="too short")
NO_APP = voice.VoiceRun()
SAMPLE = voice.VoiceRun(available=True, person=OWNER.person, sample={"added": True})
CONF = {"url": URL, "token": TOKEN, "owner": "owner", "phone": "notify.mobile_app_test"}
WORDS = "Email the plumber that Tuesday works"


@pytest.fixture
def web(monkeypatch):
    web = Web()
    web.answer(URL, {"claude_code_session_url": SESSION})
    monkeypatch.setattr(mod, "async_get_clientsession", lambda _hass: web)
    return web


@pytest.fixture
async def phone(hass, tmp_path, web):  # noqa: F811
    entry, calls = Entry(), []
    await mod.async_setup(hass, entry)
    (tmp_path / mod.CONFIG_FILE).write_text(yaml.safe_dump(CONF))

    async def notify(call):
        calls.append(call.data)

    hass.services.async_register("notify", "mobile_app_test", notify)
    yield calls
    for func in entry.unload:
        func()


async def call(hass, **data):  # noqa: F811
    return await hass.services.async_call(DOMAIN, "penny_assistant", data, blocking=True, return_response=True)


async def say(talk, who, text, func):
    token = mod.CURRENT.set(who)
    try:
        return await talk.say(text, func)
    finally:
        mod.CURRENT.reset(token)


async def ask(hass, who=OWNER, answer="yes", answered_by=SHORT):  # noqa: F811
    """The whole conversation, up to the question on the phone."""
    talk = Talk(hass)
    d = await say(talk, who, "ask my assistant", lambda: call(hass, action="draft", request=WORDS))
    if "id" not in d:
        return d
    return await say(talk, answered_by, answer, lambda: call(hass, action="send", id=d["id"]))


async def tap(hass, phone, button=0, name=None):  # noqa: F811
    hass.bus.async_fire(mod.PHONE_EVENT, {"action": name or phone[0]["data"]["actions"][button]["action"]})
    await hass.async_block_till_done()


async def test_sent_only_after_the_tap_and_only_once(hass, phone, web, caplog):  # noqa: F811
    r = await ask(hass)
    assert r["waiting_for_approval"] and r["sent"] is False and web.posts == []
    assert phone[0]["message"] == WORDS and phone[0]["data"]["actions"][0]["authenticationRequired"] is True
    assert phone[0]["data"]["actions"][0]["action"].removeprefix(mod.APPROVE) not in str(r)
    await tap(hass, phone)
    (_, url, kw), = web.posts
    assert url == URL and kw["json"]["text"].endswith(f"Request: {WORDS}") and kw["allow_redirects"] is False
    assert kw["headers"]["Authorization"] == f"Bearer {TOKEN}" and phone[1]["data"]["url"] == SESSION
    await tap(hass, phone)
    assert len(web.posts) == 1 and "no longer waiting" in phone[2]["message"]
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("who", [OTHER, UNKNOWN, SHORT, NO_APP, SAMPLE, None])
async def test_only_the_owners_voice_can_ask(hass, phone, web, who):  # noqa: F811
    assert "Not passed on" in (await ask(hass, who))["error"]
    assert phone == [] and web.posts == []


@pytest.mark.parametrize("who", [OTHER, GUEST, NO_APP, None])
async def test_nobody_else_can_answer(hass, phone, web, who):  # noqa: F811
    assert "Not passed on" in (await ask(hass, answered_by=who))["error"]
    assert phone == []


async def test_an_unclear_yes_counts(hass, phone, web):  # noqa: F811
    assert (await ask(hass, answered_by=UNKNOWN))["waiting_for_approval"]


async def test_not_from_another_conversation(hass, phone, web):  # noqa: F811
    d = await say(Talk(hass), OWNER, "x", lambda: call(hass, action="draft", request=WORDS))
    r = await say(Talk(hass), OWNER, "yes", lambda: call(hass, action="send", id=d["id"]))
    assert r["error"] and phone == []


async def test_not_without_an_answer_or_after_a_no(hass, phone, web):  # noqa: F811
    async def both():
        d = await call(hass, action="draft", request=WORDS)
        return await call(hass, action="send", id=d["id"])

    assert "wait for the answer" in (await say(Talk(hass), OWNER, "x", both))["error"]
    assert "did not say yes" in (await ask(hass, answer="no, never mind"))["error"]
    assert phone == []


async def test_declined_guessed_or_late_taps_send_nothing(hass, phone, web, monkeypatch):  # noqa: F811
    await ask(hass)
    await tap(hass, phone, name=f"{mod.APPROVE}guess")
    await tap(hass, phone, button=1)
    await tap(hass, phone)
    assert web.posts == []
    phone.clear()
    await ask(hass)
    later = dt_util.utcnow() + mod.TTL
    monkeypatch.setattr(mod.dt_util, "utcnow", lambda: later)
    await tap(hass, phone)
    assert web.posts == [] and "no longer waiting" in phone[-1]["message"]


async def test_an_unreachable_phone_means_no(hass, phone, web):  # noqa: F811
    hass.services.async_remove("notify", "mobile_app_test")
    assert "could not be asked" in (await ask(hass))["error"] and web.posts == []


async def test_limits(hass, phone, web):  # noqa: F811
    r = await say(Talk(hass), OWNER, "x", lambda: call(hass, action="draft", request="x" * (mod.MAX_REQUEST + 1)))
    assert "Too long" in r["error"]
    for _ in range(mod.PER_DAY):
        assert (await ask(hass))["waiting_for_approval"]
    assert "in a day" in (await ask(hass))["error"] and len(phone) == mod.PER_DAY


@pytest.mark.parametrize("change", [{"url": "https://evil.example/fire"}, {"token": ""}, {"owner": ""}, {"phone": ""},
                                    {"phone": "notify.notify"}])
async def test_off_until_set_up(hass, phone, web, tmp_path, change):  # noqa: F811
    (tmp_path / mod.CONFIG_FILE).write_text(yaml.safe_dump({**CONF, **change}))
    assert (await ask(hass))["error"] == mod.NOT_SET_UP


@pytest.mark.parametrize(("answer", "says"), [({"status": 401}, "did not start"), ({"exc": TimeoutError()}, "may or may not")])
async def test_trouble_is_told_and_not_retried(hass, phone, web, answer, says):  # noqa: F811
    web.answer(URL, {}, **answer)
    await ask(hass)
    await tap(hass, phone)
    await tap(hass, phone)
    assert len(web.posts) == 1 and says in phone[1]["message"]


async def test_not_outside_a_conversation(hass, phone):  # noqa: F811
    assert "only works while talking" in (await call(hass, action="draft", request="x"))["error"]


@pytest.mark.skipif("PENNY_ASSISTANT_YAML" not in os.environ, reason="PENNY_ASSISTANT_YAML not set")
async def test_the_real_scripts(hass, phone, web):  # noqa: F811
    ha = yaml.safe_load(Path(os.environ["PENNY_ASSISTANT_YAML"]).read_text())
    assert await async_setup_component(hass, "script", {"script": ha})

    async def script(name, **data):
        return await hass.services.async_call("script", name, data, blocking=True, return_response=True)

    talk = Talk(hass)
    d = await say(talk, OWNER, "x", lambda: script("penny_assistant_draft", request=WORDS))
    r = await say(talk, SHORT, "yes", lambda: script("penny_assistant_send", id=d["id"]))
    assert r["waiting_for_approval"]
    await tap(hass, phone)
    assert len(web.posts) == 1
