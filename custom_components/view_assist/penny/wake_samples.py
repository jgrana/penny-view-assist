"""Penny: recordings of the family saying "Hey Penny", to train the wake word on real voices.

"Hey Penny, practice your name" (see voice.py) asks for the wake word twenty times, said in different ways. The
audio comes through the wall's own microphone and is exactly what the wake word detector hears. Nothing is trained
here: penny/wakeword/ (on a Mac) does that. Until they are fetched, the recordings sit in /share/penny_wake/ on the Pi.
That folder is not in Home Assistant's automatic backups, which also go to the cloud: voices never leave the house.
They never belong in a repository either.
"""

from __future__ import annotations

import base64
import re
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

RATE = 16000
SHARE = Path("/share")  # Home Assistant OS; elsewhere, the config folder
FOLDER = "view_assist/penny_wake"
KEEP = 400  # files

# How to say it, in order. Misses happen with fast, quiet and far away ones, so most are those.
STYLES = (
    ("normal", "in your normal voice"),
    ("normal", "again, just like that"),
    ("normal", "once more"),
    ("fast", "now quickly"),
    ("fast", "even quicker, run it together"),
    ("fast", "quick again"),
    ("quiet", "now quietly, like someone is asleep"),
    ("quiet", "quietly again"),
    ("tired", "low and tired, like it's early morning"),
    ("away", "now turn your head away from me"),
    ("away", "look the other way again"),
    ("busy", "like you're busy with something else"),
    ("far", "take a few steps back and say it"),
    ("far", "from there again"),
    ("far", "quickly, from there"),
    ("room", "now go across the room and say it"),
    ("room", "from there again"),
    ("room", "quickly, from there"),
    ("room", "don't raise your voice, just say it"),
    ("room", "last one, however you like"),
)

PRACTICE = re.compile(
    r"\b(?:practi[cs]e|learn|train|teach|work on)\b.*\b(?:your (?:own )?name|(?:hey|hay|a)[, ]+penn(?:y|ie)|wake ?word"
    r"|how (?:i|we) (?:say|call)|(?:to )?hear(?:ing)? me)\b", re.I)


@dataclass
class Heard:
    """What is in one recording."""

    ok: bool
    reason: str = ""  # nothing | long
    seconds: float = 0.0  # from the start to the end of the words
    level: float = -120.0  # dBFS of the words
    noise: float = -120.0  # dBFS of the room


def listen(pcm: bytes, words: str) -> Heard:
    """Is this one short phrase?"""
    audio = np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32) / 32768.0
    size = RATE // 50
    count = len(audio) // size
    if count < 10:
        return Heard(False, "nothing")
    db = 20 * np.log10(np.sqrt(np.mean(audio[: count * size].reshape(count, size) ** 2, axis=1)) + 1e-6)
    noise = float(np.percentile(db, 15))
    loud = np.flatnonzero(db > max(noise + 8.0, -70.0))
    if len(loud) < 8:
        return Heard(False, "nothing", noise=round(noise, 1))
    seconds = float(loud[-1] - loud[0] + 1) / 50
    heard = Heard(True, "", round(seconds, 2), round(float(np.percentile(db[loud], 70)), 1), round(noise, 1))
    if len(words.split()) > 5 or (seconds > 2.6 and len(words.split()) != 2):
        heard.ok, heard.reason = False, "long"
    return heard


def folder(config: Path) -> Path:
    return SHARE / "penny_wake" if SHARE.is_dir() else config / FOLDER


def save(folder: Path, person: str, stamp: str, style: str, pcm: bytes) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    files = sorted(folder.glob("*.wav"), key=lambda f: f.stat().st_mtime)
    for old in files[: max(0, len(files) - KEEP + 1)]:
        old.unlink()
    name = f"{person}_{stamp}_{style}.wav"
    with wave.open(str(folder / name), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(pcm[: len(pcm) - len(pcm) % 2])
    return name


def listing(folder: Path) -> list[dict[str, Any]]:
    out = []
    for f in sorted(folder.glob("*.wav")) if folder.exists() else []:
        with wave.open(str(f), "rb") as wav:
            pcm = wav.readframes(wav.getnframes())
        heard = asdict(listen(pcm, "hey penny"))
        out.append({"name": f.name, "person": f.name.split("_")[0], "style": f.stem.rsplit("_", 1)[-1],
                    **{k: heard[k] for k in ("seconds", "level", "noise")}})
    return out


def _file(folder: Path, name: str) -> Path:
    path = folder / Path(name).name
    if path.suffix != ".wav" or not path.is_file():
        raise ValueError("no such recording")
    return path


def read(folder: Path, name: str) -> str:
    return base64.b64encode(_file(folder, name).read_bytes()).decode()


def delete(folder: Path, name: str | None, person: str | None) -> int:
    files = [_file(folder, name)] if name else [f for f in folder.glob("*.wav") if f.name.startswith(f"{person}_")] if person else []
    for f in files:
        f.unlink()
    return len(files)
