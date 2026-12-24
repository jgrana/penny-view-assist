"""Penny: what Plex's lists mean, without Home Assistant or the network (tests: penny/tests/test_plex.py)."""

from __future__ import annotations

import difflib
import re
from typing import Any
from xml.etree.ElementTree import Element, fromstring

KINDS = {"movie", "show", "episode"}


def _int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _score(value: Any) -> float | None:
    try:
        return round(float(value), 1) if value else None
    except ValueError:
        return None


def compact(el: Element) -> dict[str, Any] | None:
    """One film, series or episode, with only what a tile needs."""
    a = el.attrib
    kind = a.get("type")
    if kind not in KINDS or not a.get("ratingKey"):
        return None
    ms, at = _int(a.get("duration")), _int(a.get("viewOffset"))
    out: dict[str, Any] = {"id": a["ratingKey"], "type": kind, "title": a.get("title") or "", "year": _int(a.get("year")) or None,
                           "minutes": round(ms / 60000) or None, "rated": a.get("contentRating") or None,
                           "score": _score(a.get("audienceRating") or a.get("rating")), "added": _int(a.get("addedAt"))}
    if kind == "show":
        out["episodes"] = _int(a.get("leafCount"))
        out["left"] = max(0, out["episodes"] - _int(a.get("viewedLeafCount")))
        out["seen"] = out["episodes"] > 0 and out["left"] == 0
    else:
        out["seen"] = _int(a.get("viewCount")) > 0
        out["progress"] = round(at / ms, 3) if ms and at else 0
        out["left_minutes"] = round((ms - at) / 60000) if ms and at else None
        if (file := file_of(el)) and file["note"]:
            out["tv_note"] = file["note"]
    if kind == "episode":
        out |= {"show": a.get("grandparentTitle") or "", "show_id": a.get("grandparentRatingKey"),
                "season": _int(a.get("parentIndex")), "episode": _int(a.get("index"))}
    return {k: v for k, v in out.items() if v is not None}


def pictures(el: Element) -> dict[str, str]:
    """The paths of its pictures on the Plex server."""
    a = el.attrib
    if a.get("type") == "episode":
        found = {"poster": a.get("grandparentThumb") or a.get("parentThumb") or a.get("thumb"), "still": a.get("thumb"), "art": a.get("art") or a.get("grandparentArt")}
    else:
        found = {"poster": a.get("thumb"), "still": a.get("art") or a.get("thumb"), "art": a.get("art")}
    return {k: v for k, v in found.items() if v and v.startswith("/library/")}


def tags(el: Element, name: str, most: int) -> list[str]:
    """Genres or actors."""
    return [t.attrib["tag"] for t in el.findall(name) if t.attrib.get("tag")][:most]


def seasons(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Episodes by season, specials last."""
    by: dict[int, list[dict[str, Any]]] = {}
    for e in episodes:
        by.setdefault(e["season"], []).append(e)
    return [{"season": n, "name": f"Season {n}" if n else "Specials", "episodes": by[n]} for n in sorted(by, key=lambda n: (n == 0, n))]


def _norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9 ]+", "", str(text).lower().replace("&", " and ").replace("-", " "))
    return re.sub(r"\s+", " ", re.sub(r"^(the|a|an) ", "", text.strip())).strip()


def best(title: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The film or series a spoken title means. None when nothing is close enough: never play a guess."""
    want = _norm(title)
    if not want:
        return None
    names = [(_norm(i["title"]), i) for i in items if i["type"] != "episode"]
    exact = [i for n, i in names if n == want]
    if exact:
        return max(exact, key=lambda i: i.get("year") or 0)
    if len(want) >= 4:
        starts = [i for n, i in names if n.startswith(want + " ")]
        if len(starts) == 1:
            return starts[0]
    close = difflib.get_close_matches(want, [n for n, _ in names], n=1, cutoff=0.82)
    return next((i for n, i in names if n == close[0]), None) if close else None


def spoken(item: dict[str, Any]) -> str:
    """What is playing, to say or show."""
    if item["type"] == "episode":
        where = f"season {item['season']}, episode {item['episode']}" if item.get("season") else item["title"]
        return f"{item['show']}, {where}"
    return item["title"]


DIRECT = {"container": {"mp4", "mov", "m4v", "mkv", "mpegts", "ts"}, "video": {"h264", "hevc", "mpeg4", "mpeg2video", "vp9", "av1"},
          "audio": {"aac", "ac3", "eac3", "mp3", "mp2", "opus", "flac", "pcm", ""}}
MIME = {"mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/mp4", "mkv": "video/x-matroska", "mpegts": "video/mp2t", "ts": "video/mp2t"}


NAMES = {"dca": "DTS", "dts": "DTS", "truehd": "TrueHD", "vc1": "VC-1", "msmpeg4v3": "DivX"}


def file_of(el: Element) -> dict[str, Any] | None:
    """The file to send for a film or episode: of several versions, the first a Samsung TV can play as it is."""
    first = None
    for media in el.findall("Media"):
        part = media.find("Part")
        if part is None or not part.attrib.get("key"):
            continue
        a = media.attrib
        kind = (part.attrib.get("container") or a.get("container") or "").lower()
        video = (a.get("videoCodec") or "").lower()
        sound = next((s.attrib.get("codec", "") for s in part.findall("Stream") if s.attrib.get("streamType") == "2" and s.attrib.get("selected") == "1"),
                     a.get("audioCodec") or "").lower()
        note = ""
        if kind and kind not in DIRECT["container"]:
            note = f"The TV may not play this one: it's in {kind.upper()} format."
        elif video and video not in DIRECT["video"]:
            note = f"The TV may not play this one: its picture is {NAMES.get(video, video.upper())}."
        elif sound not in DIRECT["audio"]:
            note = f"The TV may play this one without sound: it's {NAMES.get(sound, sound.upper())}."
        found = {"key": part.attrib["key"], "size": _int(part.attrib.get("size")), "ms": _int(part.attrib.get("duration") or a.get("duration")),
                 "container": kind, "mime": MIME.get(kind, "video/mp4"), "video": video, "audio": sound, "note": note}
        if not note:
            return found
        first = first or found
    return first


def wake_addresses(host: str) -> list[str]:
    """Where to send the wake packet: the TV, its network, everybody."""
    parts = host.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return [host, ".".join([*parts[:3], "255"]), "255.255.255.255"]
    return ["255.255.255.255"]


def pace(size: int, ms: int) -> float:
    """Bytes a second to pass on: well ahead of what it plays, at least 12 megabits."""
    return max(1_500_000.0, 2.0 * size / (ms / 1000) if size and ms else 0)


def clock(seconds: float) -> str:
    """00:08:50. A Samsung refuses 0:08:50, which is what Home Assistant sends."""
    s = max(0, int(seconds))
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def seek_message(seconds: float) -> str:
    """Jump to a moment, in the TV's language (UPnP)."""
    return ('<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            '<s:Body><u:Seek xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"><InstanceID>0</InstanceID><Unit>REL_TIME</Unit>'
            f"<Target>{clock(seconds)}</Target></u:Seek></s:Body></s:Envelope>")


def transport_path(description: str) -> str | None:
    """Where the TV takes that: the control address of its AVTransport service."""
    root = fromstring(description)
    for service in root.iter("{urn:schemas-upnp-org:device-1-0}service"):
        found = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in service}
        if ":AVTransport:" in found.get("serviceType", ""):
            return found.get("controlURL")
    return None
