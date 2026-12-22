"""Tests for penny/walks.py (dog walks from Sniffr) and penny/hush.py (stop talking). Sniffr and the satellite are faked."""

import datetime as dt
import importlib.util
import sys
from types import SimpleNamespace

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from homeassistant.exceptions import HomeAssistantError
from test_changes import _load as load_changes, hass  # noqa: F401

ROOT = load_changes().Path(load_changes().__file__).parent


def _module(name):
    spec = importlib.util.spec_from_file_location(f"va.penny.{name}", ROOT / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


W = _module("walks")
TODAY = dt.date(2026, 12, 22)  # a Tuesday
MON = {"id": "wm", "day_of_week": 1, "window_start": "12:00:00", "window_end": "14:00:00", "walk_length_minutes": 40,
       "dog_ids": ["d1"], "effective_start": "2026-12-01", "effective_end": None}
WED = {**MON, "id": "ww", "day_of_week": 3}


def walk(i, day, **kw):
    return {"id": i, "walk_date": day, "status": "scheduled", "dog_ids": ["d1"], "duration_minutes": 40, "walker_name": "Kim Example", **kw}


def ahead(windows=(), requests=(), walks=(), waiting=(), days=14):
    return W.upcoming(list(windows), list(requests), list(walks), set(waiting), "d1", TODAY, days)


def test_weekly_windows_repeat_and_take_the_walker_from_the_walk():
    got = ahead([MON, WED], walks=[walk("a", "2026-12-23", walk_window_id="ww")])
    assert [str(w.date) for w in got] == ["2026-12-23", "2026-12-28", "2026-12-30", "2027-01-04"]
    assert (got[0].walker, got[1].walker) == ("Kim Example", None)
    assert (got[0].start, got[0].end, got[0].minutes, got[0].weekly) == (dt.time(12), dt.time(14), 40, True)


def test_window_dates_limit_it():
    assert not ahead([{**MON, "effective_end": "2026-12-27"}])
    assert [str(w.date) for w in ahead([{**MON, "effective_start": "2027-01-01"}])] == ["2027-01-04"]


@pytest.mark.parametrize("status", ["banked", "canceled", "completed"])
def test_skipped_day_disappears_but_other_weeks_stay(status):
    got = ahead([WED], walks=[walk("a", "2026-12-23", walk_window_id="ww", status=status)])
    assert [str(w.date) for w in got] == ["2026-12-30"]


def test_moved_walk_shows_once_on_its_new_day():
    got = ahead([WED], walks=[walk("a", "2026-12-24", walk_window_id="ww", client_window_start="09:00", client_window_end="11:00")])
    assert [(str(w.date), w.start.hour) for w in got] == [("2026-12-24", 9), ("2026-12-30", 12)]


def test_one_offs_and_unconfirmed():
    req = {"id": "r1", "walk_date": "2027-01-02", "window_start": "12:00", "window_end": "15:00", "walk_length_minutes": 40,
           "dog_ids": ["d1"], "status": "approved"}
    got = ahead(requests=[req, {**req, "id": "r2", "status": "rejected"}, {**req, "id": "r3", "dog_ids": ["other"]}], waiting=["r1"])
    assert [(w.uid, w.weekly, w.state, w.end.hour) for w in got] == [("request-r1", False, "unconfirmed", 15)]


def test_finished_and_other_peoples_dogs():
    rows = [walk("a", "2026-12-21", status="completed", client_walk_windows={"window_start": "12:00", "window_end": "14:00"}),
            walk("b", "2026-12-21", status="canceled"), walk("c", "2026-12-21", status="completed", dog_ids=["x"]),
            walk("d", "2026-12-20", status="completed", scheduled_time="23:50:00")]
    got = W.finished(rows, "d1", TODAY)
    assert [w.uid for w in got] == ["done-a", "done-d"] and got[1].end == dt.time(23, 59)


class Sniffr:
    def __init__(self):
        self.logins, self.password, self.token, self.gets = 0, "right", "t1", []

    def app(self):
        async def login(request):
            self.logins += 1
            if (await request.json())["password"] != self.password:
                return web.json_response({"error": "no"}, status=401)
            return web.json_response({"token": self.token, "user": {"tenant_id": "ten"}})

        async def read(request):
            self.gets.append(request.path)
            if request.headers.get("Authorization") != f"Bearer {self.token}":
                return web.json_response({}, status=401)
            return web.json_response({
                "/api/dogs/": {"dogs": [{"id": "d1", "name": "Rex"}]}, "/api/client-windows/": {"windows": [WED]},
                "/api/walks/": {"walks": [walk("a", "2026-12-21", status="completed", scheduled_time="12:00")]},
            }.get(request.path, {}))

        app = web.Application()
        app.router.add_post("/api/auth/login", login)
        app.router.add_get("/{x:.*}", read)
        return app


async def test_client_signs_in_once_and_again_when_the_token_runs_out(monkeypatch):
    fake = Sniffr()
    async with TestServer(fake.app()) as server, ClientSession() as session:
        monkeypatch.setattr(W, "API", str(server.make_url("")).rstrip("/"))
        c = W.Sniffr(session, "me@example.com", "right")
        got = await c.walks(TODAY)
        assert c.dog_name == "Rex" and got[0].state == "done" and str(got[1].date) == "2026-12-23"
        await c.walks(TODAY)
        assert fake.logins == 1
        fake.token = "t2"
        await c.walks(TODAY)
        assert fake.logins == 2
        with pytest.raises(W.SniffrRefused):
            await W.Sniffr(session, "me@example.com", "wrong").walks(TODAY)


def test_config_is_made_once_and_blank_means_off(tmp_path):
    p = tmp_path / "view_assist" / "penny_sniffr.yaml"
    assert W.load_config(p) == {"email": "", "password": "", "dog": ""}
    p.write_text('email: " a@b.c "\npassword: "x y "\n')
    assert W.load_config(p) == {"email": "a@b.c", "password": "x y ", "dog": ""}


def test_a_typo_in_the_file_never_shows_the_password(tmp_path):
    p = tmp_path / "penny_sniffr.yaml"
    p.write_text('email: "a@b.c"\npassword: "se"cret\\"\n')
    got = W.load_config(p)
    assert got["broken"] and "cret" not in str(got)


async def test_hush_sends_the_stop_after_the_hello(hass, monkeypatch):  # noqa: F811
    sys.modules.setdefault("va.const", SimpleNamespace(DOMAIN="view_assist"))
    H = _module("hush")
    said = []

    async def ws(request):
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        await sock.send_json({"event": "hello"})
        async for m in sock:
            said.append(m.json())
        return sock

    app = web.Application()
    app.router.add_get("/v2", ws)
    async with ClientSession() as session:
        monkeypatch.setattr(H, "async_get_clientsession", lambda _: session)
        async with TestServer(app) as server:
            monkeypatch.setattr(H, "CONTROL_URL", str(server.make_url("/v2")).replace("http", "ws"))
            H.async_setup(hass)
            await hass.services.async_call("view_assist", "penny_hush", {}, blocking=True)
        assert said == [{"command": "listening_stop"}]
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call("view_assist", "penny_hush", {}, blocking=True)


async def test_calendar_entity(hass, monkeypatch, tmp_path):  # noqa: F811
    """Off until the sign-in is typed in; shows the walks; a refused password is not tried again until the file changes."""
    sys.modules["va.penny"].walks = W
    sys.modules["va.penny"].walks_copy = _module("walks_copy")
    hass.config.config_dir = str(tmp_path)
    typed = SimpleNamespace(VAConfigEntry=object, VAType=object, __name__="va.typed")
    monkeypatch.setitem(sys.modules, "va.typed", typed)
    spec = importlib.util.spec_from_file_location("va.calendar", ROOT.parent / "calendar.py")
    C = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(C)
    fake = Sniffr()
    path = tmp_path / "penny_sniffr.yaml"
    today = C.dt_util.now().date()
    async with TestServer(fake.app()) as server, ClientSession() as session:
        monkeypatch.setattr(W, "API", str(server.make_url("")).rstrip("/"))
        monkeypatch.setattr(C, "async_create_clientsession", lambda _: session)
        cal = C.PennyWalksCalendar(hass)
        cal._path = path
        await cal.async_update()
        assert cal.extra_state_attributes["status"] == "not set up" and cal.event is None and fake.logins == 0
        path.write_text("email: a@b.c\npassword: wrong\n")
        await cal.async_update()
        await cal.async_update()
        assert cal.extra_state_attributes["status"] == "sign-in refused" and fake.logins == 1
        path.write_text("email: a@b.c\npassword: right\n")
        await cal.async_update()
        await cal.async_update()
        assert cal.extra_state_attributes["status"] == "ok" and fake.logins == 2 and fake.gets.count("/api/walks/") == 1
        assert cal.event.summary.startswith("Rex’s walk")
        assert "40 minute walk. Every week" == cal.event.description
        now = C.dt_util.now()
        week = await cal.async_get_events(hass, now, now + dt.timedelta(days=7))
        assert week and all(e.start_datetime_local.weekday() == 2 for e in week) and today


class Google:
    """A calendar entity like Home Assistant's Google one."""

    def __init__(self, events=()):
        self.events, self.n, self.ready = list(events), 0, True

    def get_entity(self, entity_id):
        return self if entity_id == "calendar.shared" else None

    async def async_get_events(self, hass, start, end):  # noqa: F811
        if not self.ready:
            raise HomeAssistantError("Sync from server has not completed")
        return [e for e in self.events if e.start_datetime_local < end and e.end_datetime_local > start]

    async def async_create_event(self, dtstart, dtend, summary, description):
        self.n += 1
        self.events.append(ev(dtstart, dtend, summary, description, f"g{self.n}"))

    async def async_delete_event(self, uid):
        self.events = [e for e in self.events if e.uid != uid]


def ev(start, end, summary, description="40 minute walk", uid=None):
    from homeassistant.components.calendar import CalendarEvent

    return CalendarEvent(start=start, end=end, summary=summary, description=description, uid=uid)


async def test_copies_follow_the_walks_and_leave_other_events_alone(hass):  # noqa: F811
    from homeassistant.util import dt as dt_util

    X = _module("walks_copy")
    zone = dt_util.get_default_time_zone()
    now = dt.datetime(2026, 12, 22, 13, tzinfo=zone)
    day = lambda d, h=12: dt.datetime(2026, 12, d, h, tzinfo=zone)  # noqa: E731
    mine = ev(day(23), day(23, 14), "Rex\u2019s walk", "typed by hand", "hand")
    over = ev(day(21), day(21, 14), "Rex\u2019s walk", X.MARK, "over")
    g = Google([mine, over])
    hass.data["calendar"] = g
    c = X.Copier(hass)
    walks = [ev(day(d), day(d, 14), "Rex\u2019s walk") for d in (21, 23, 28, 30)]
    await c.sync("", walks, now, 42)
    assert c.status == "off" and g.n == 0
    await c.sync("calendar.nope", walks, now, 42)
    assert "not found" in c.status
    g.ready = False
    await c.sync("calendar.shared", walks, now, 42)
    assert c.status == "not updated" and g.n == 0
    g.ready = True
    for _ in range(3):
        await c.sync("calendar.shared", walks, now, 42)
    assert c.status == "ok" and g.n == 3 and mine in g.events and over in g.events  # once each, not the one that's over
    # The walker gets a name: replaced at once. Still one event that day.
    walks[2] = ev(day(28), day(28, 14), "Rex\u2019s walk \u00b7 Kim")
    await c.sync("calendar.shared", walks, now, 42)
    assert [e.summary for e in g.events if e.start_datetime_local == day(28)] == ["Rex\u2019s walk \u00b7 Kim"]
    # A skipped walk goes after the second read; one bad read doesn't remove anything.
    await c.sync("calendar.shared", [], now, 42)
    assert len(g.events) == 5
    await c.sync("calendar.shared", walks, now, 42)
    await c.sync("calendar.shared", walks[:3], now, 42)
    await c.sync("calendar.shared", walks[:3], now, 42)
    assert not [e for e in g.events if e.start_datetime_local == day(30)] and mine in g.events and over in g.events
