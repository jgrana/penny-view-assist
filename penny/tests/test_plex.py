"""Plex's lists, spoken titles and finding the TV."""

import importlib.util
from pathlib import Path
from xml.etree.ElementTree import fromstring

SRC = Path(__file__).parents[2] / "custom_components/view_assist/penny/plex_logic.py"
spec = importlib.util.spec_from_file_location("plex_logic", SRC)
pl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pl)

FILM = '<Video ratingKey="7" type="movie" title="Paddington 2" year="2017" duration="6240000" viewOffset="3120000" audienceRating="8.8" contentRating="PG" thumb="/library/metadata/7/thumb/1" art="/library/metadata/7/art/1" addedAt="5"/>'
SHOW = '<Directory ratingKey="9" type="show" title="Bluey" leafCount="10" viewedLeafCount="4" thumb="/library/metadata/9/thumb/1"/>'
EP = '<Video ratingKey="11" type="episode" title="Camping" grandparentTitle="Bluey" grandparentRatingKey="9" parentIndex="1" index="43" viewCount="1" thumb="/library/metadata/11/thumb/1" grandparentThumb="/library/metadata/9/thumb/1"/>'


def test_items():
    film = pl.compact(fromstring(FILM))
    assert (film["minutes"], film["progress"], film["left_minutes"], film["seen"], film["score"]) == (104, 0.5, 52, False, 8.8)
    show = pl.compact(fromstring(SHOW))
    assert (show["left"], show["seen"]) == (6, False)
    ep = pl.compact(fromstring(EP))
    assert (ep["show"], ep["season"], ep["episode"], ep["seen"]) == ("Bluey", 1, 43, True)
    assert pl.spoken(ep) == "Bluey, season 1, episode 43"
    assert pl.compact(fromstring('<Directory type="season" ratingKey="1"/>')) is None


def test_pictures_only_from_the_library():
    assert pl.pictures(fromstring(EP)) == {"poster": "/library/metadata/9/thumb/1", "still": "/library/metadata/11/thumb/1"}
    assert pl.pictures(fromstring('<Video type="movie" ratingKey="1" thumb="http://evil/x"/>')) == {}


def test_seasons_put_specials_last():
    eps = [{"season": s, "episode": 1} for s in (0, 2, 1)]
    assert [s["name"] for s in pl.seasons(eps)] == ["Season 1", "Season 2", "Specials"]


def test_spoken_titles():
    items = [{"id": str(n), "type": "movie", "title": t} for n, t in enumerate(["Paddington", "Paddington 2", "The Incredibles", "Spider-Man: Homecoming", "Up"])]
    title = lambda s: (pl.best(s, items) or {}).get("title")  # noqa: E731
    assert title("paddington") == "Paddington"
    assert title("Paddington 2.") == "Paddington 2"
    assert title("Incredibles") == "The Incredibles"
    assert title("spiderman homecoming") == "Spider-Man: Homecoming"
    assert title("up") == "Up"
    assert title("frozen") is None
    assert title("") is None


def test_the_right_tv():
    tvs = [{"name": "Frame", "product": "Plex for Samsung"}, {"name": "TV 2023", "product": "Plex for Samsung"}]
    assert pl.pick_client(tvs, "TV 2023") == 1
    assert pl.pick_client(tvs[:1], "TV 2023") == 0
    assert pl.pick_client([tvs[0], {"name": "Other", "product": "Plex for Samsung"}], "TV 2023") is None
    assert pl.pick_client([], "TV 2023") is None


def test_wake_addresses():
    assert pl.wake_addresses("192.168.0.9") == ["192.168.0.9", "192.168.0.255", "255.255.255.255"]
    assert pl.wake_addresses("tv.local") == ["255.255.255.255"]
