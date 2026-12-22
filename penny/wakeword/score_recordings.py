"""How well does a wake word model hear these recordings? Streams each WAV through it, as the wall does.

    python score_recordings.py MODEL.tflite FOLDER [--cutoffs 0.8,0.9] [--gains 0,-20] [--limit 300] [--each]

A recording counts as heard when the mean of the last five scores passes the cutoff, like the satellite app.
--gains tries the recordings quieter or louder (dB). Needs the training venv (microwakeword).
"""

import argparse
import wave
from pathlib import Path

import numpy as np
from microwakeword.inference import Model

RATE, WINDOW = 16000, 5


def load(path):
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, path
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)


def score(model, audio, gain_db, rng):
    """Highest windowed score. A second of faint room noise first, so the model has settled."""
    x = np.concatenate([np.zeros(RATE), audio, np.zeros(RATE // 2)]) * 10 ** (gain_db / 20)
    x = np.clip(x + rng.normal(0, 1.0, len(x)), -32768, 32767).astype(np.int16)
    model.model.reset_all_variables() if hasattr(model.model, "reset_all_variables") else None
    p = np.asarray(model.predict_clip(x, step_ms=10), dtype=np.float32).reshape(-1)
    if len(p) < WINDOW:
        return 0.0
    return float(np.convolve(p, np.ones(WINDOW) / WINDOW, mode="valid").max())


def main():
    a = argparse.ArgumentParser()
    a.add_argument("model")
    a.add_argument("folder")
    a.add_argument("--cutoffs", default="0.72,0.8,0.9")
    a.add_argument("--gains", default="0")
    a.add_argument("--limit", type=int, default=0)
    a.add_argument("--each", action="store_true")
    o = a.parse_args()
    files = sorted(Path(o.folder).glob("*.wav"))
    if o.limit and len(files) > o.limit:
        files = [files[i] for i in np.random.default_rng(7).choice(len(files), o.limit, replace=False)]
    cutoffs = [float(c) for c in o.cutoffs.split(",")]
    print(f"{len(files)} recordings, {Path(o.model).name}")
    for gain in (float(g) for g in o.gains.split(",")):
        rng = np.random.default_rng(3)
        got = np.array([score(Model(o.model), load(f), gain, rng) for f in files])
        print(f"gain {gain:+.0f} dB: " + "  ".join(f"cutoff {c:.2f}: heard {np.mean(got > c):.0%}" for c in cutoffs))
        if o.each:
            for f, s in zip(files, got, strict=True):
                print(f"   {s:.2f}  {f.name}")


if __name__ == "__main__":
    main()
