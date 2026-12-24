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


def test_what_the_tv_can_play():
    def film(container, video, audio, extra=""):
        return pl.file_of(fromstring(f'<Video><Media container="{container}" videoCodec="{video}" audioCodec="{audio}"><Part key="/library/parts/1/2/file.{container}" size="9" container="{container}">{extra}</Part></Media></Video>'))
    good = film("mkv", "hevc", "eac3")
    assert (good["note"], good["mime"], good["size"]) == ("", "video/x-matroska", 9)
    assert "without sound: it's DTS" in film("mkv", "h264", "dca")["note"]
    assert "in AVI format" in film("avi", "mpeg4", "mp3")["note"]
    assert film("mkv", "h264", "dca", '<Stream streamType="2" codec="ac3" selected="1"/>')["note"] == ""
    two = '<Video type="movie" ratingKey="1">' + "".join(f'<Media container="mkv" videoCodec="h264" audioCodec="{a}"><Part key="/{a}" container="mkv"/></Media>' for a in ("dca", "ac3")) + "</Video>"
    assert pl.file_of(fromstring(two))["key"] == "/ac3"
    assert "tv_note" not in pl.compact(fromstring(two))
    assert pl.file_of(fromstring("<Video/>")) is None


def test_wake_addresses():
    assert pl.wake_addresses("192.168.0.9") == ["192.168.0.9", "192.168.0.255", "255.255.255.255"]
    assert pl.wake_addresses("tv.local") == ["255.255.255.255"]


def test_pace():
    assert pl.pace(0, 0) == 1_500_000
    assert pl.pace(9_000_000_000, 3_600_000) == 5_000_000


def test_jumping():
    assert [pl.clock(s) for s in (530.6, 3725, -4)] == ["00:08:50", "01:02:05", "00:00:00"]
    assert "<Target>00:08:50</Target>" in pl.seek_message(530)
    xml = ('<root xmlns="urn:schemas-upnp-org:device-1-0"><device><serviceList>'
           "<service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType><controlURL>/a</controlURL></service>"
           "<service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType><controlURL>/upnp/control/AVTransport1</controlURL></service>"
           "</serviceList></device></root>")
    assert pl.transport_path(xml) == "/upnp/control/AVTransport1"


def test_never_converts():
    source = (SRC.parent / "plex.py").read_text()
    assert "/video/:/transcode" not in source
