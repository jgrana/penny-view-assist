"""Asking for movies and series: what Seerr's answers become, and what it says when something is in the way."""

import importlib.util
import sys
import types
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

ROOT = Path(__file__).parents[2] / "custom_components" / "view_assist"


def _load():
    for name, path in (("vs", ROOT), ("vs.penny", ROOT / "penny")):
        pkg = types.ModuleType(name)
        pkg.__path__ = [str(path)]
        sys.modules[name] = pkg
    const = types.ModuleType("vs.const")
    const.DOMAIN = "view_assist"
    sys.modules["vs.const"] = const
    spec = importlib.util.spec_from_file_location("vs.penny.seerr", ROOT / "penny" / "seerr.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


m = _load()

MOVIE = {"id": 1, "media_type": "movie", "title": "Paddington in Peru", "release_date": date(2024, 11, 8), "overview": "A bear.",
         "poster_path": "/abc-1.jpg", "media_info": None}
SERIES = {"id": 2, "media_type": "tv", "name": "Bluey", "first_air_date": date(2018, 10, 1), "overview": "", "poster_path": None, "media_info": {"status": 4}}
PERSON = {"id": 3, "media_type": "person", "name": "Paul King"}


class House:
    """Home Assistant with a Seerr that answers what it is told to."""

    def __init__(self, answers, loaded=True, there=True):
        self.calls, self.answers = [], answers
        entry = SimpleNamespace(entry_id="E1")
        self.config_entries = SimpleNamespace(
            async_loaded_entries=lambda d: [entry] if loaded and there and d == "overseerr" else [],
            async_entries=lambda d: [entry] if there else [])
        self.services = SimpleNamespace(async_call=self._call)

    async def _call(self, domain, service, data, blocking, return_response):
        self.calls.append((service, data))
        answer = self.answers[service]
        if isinstance(answer, Exception):
            raise answer
        return answer


async def test_search_leaves_people_out_and_knows_what_can_be_asked_for():
    s = m.Seerr(House({"search_media": {"results": [MOVIE, PERSON, SERIES, MOVIE | {"id": 4, "media_info": {"status": 5}}]}}))
    a, b, c = await s.find("paddington")
    assert (a["kind"], a["year"], a["status"], a["can_request"]) == ("movie", 2024, "", True)
    assert a["poster"] == "https://image.tmdb.org/t/p/w342/abc-1.jpg"
    assert (b["kind"], b["status"], b["can_request"], b["poster"]) == ("series", "Partly on Plex", True, None)
    assert (c["status"], c["can_request"]) == ("On Plex", False)
    assert await s.find(" a ") == []


def test_only_tmdb_pictures():
    assert m.compact(MOVIE | {"poster_path": "/../x.jpg"})["poster"] is None
    assert m.compact(MOVIE | {"poster_path": "http://evil/x.jpg"})["poster"] is None


@pytest.mark.parametrize(("said", "wanted"), [("all", "all"), ("first", [1]), ("2 and 1", [1, 2]), ("seasons 3, 4", [3, 4]), ("", None), ("0", None), ("the good ones", None)])
def test_seasons(said, wanted):
    assert m.seasons_of(said) == wanted


async def test_requests_a_movie_and_a_season():
    house = House({"request_media": {"request": {"status": 2}}})
    s = m.Seerr(house)
    assert "shows up on Plex" in await s.request(1, "movie", "")
    await s.request(2, "series", "first")
    assert house.calls == [("request_media", {"media_type": "movie", "media_id": 1, "config_entry_id": "E1"}),
                           ("request_media", {"media_type": "tv", "media_id": 2, "seasons": [1], "config_entry_id": "E1"})]
    house.answers = {"request_media": {"request": {"status": 1}}}
    assert "approved" in await s.request(1, "movie", "")


async def test_a_series_needs_to_know_which_seasons():
    house = House({})
    with pytest.raises(m.SeerrError, match="Which seasons"):
        await m.Seerr(house).request(2, "series", "")
    assert not house.calls


async def test_says_plainly_what_is_in_the_way():
    with pytest.raises(m.SeerrError, match="isn't connected"):
        await m.Seerr(House({}, there=False)).find("bluey")
    with pytest.raises(m.SeerrError, match="isn't answering"):
        await m.Seerr(House({}, loaded=False)).find("bluey")
    twice = ServiceValidationError(translation_domain="overseerr", translation_key="nothing_to_request")
    with pytest.raises(m.SeerrError, match="asked for already"):
        await m.Seerr(House({"request_media": twice})).request(1, "movie", "")
    with pytest.raises(m.SeerrError, match="didn't answer"):
        await m.Seerr(House({"search_media": HomeAssistantError("https://secret.example")})).find("bluey")


async def test_the_list_and_that_it_is_kept_for_a_minute():
    who = {"display_name": "Ann"}
    film = {k: v for k, v in MOVIE.items() if k != "media_type"} | {"media_info": {"status": 3}}
    show = {k: v for k, v in SERIES.items() if k != "media_type"}
    at = datetime(2026, 12, 30, 9)
    house = House({"get_requests": {"requests": [
        {"id": 9, "status": 2, "created_at": at, "requested_by": who, "media": film},
        {"id": 8, "status": 3, "created_at": at, "requested_by": who, "media": show},
        {"id": 7, "status": 2, "created_at": at, "requested_by": who, "media": {}},
    ]}, })
    s = m.Seerr(house)
    a, b = await s.requests()
    assert (a["title"], a["kind"], a["status"], a["asked"], a["by"]) == ("Paddington in Peru", "movie", "On its way", "2026-12-30", "Ann")
    assert (b["title"], b["kind"], b["status"]) == ("Bluey", "series", "Declined")
    await s.requests()
    assert len(house.calls) == 1
