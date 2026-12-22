"""Turn raw recordings of "Hey Penny" into training clips, and keep some apart to test with.

    python prepare_recordings.py          # in the training folder (~/penny-wakeword) or with WORK set

real_raw/*.wav -> real_positives/ (cut to the two words: the trainer needs a clip to end where "Penny" ends)
              -> real_test/      (every fourth of each person and way of saying it, whole, never trained on)
"""

import os
import shutil
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile

RATE = 16000
WORK = Path(os.environ.get("WORK", Path.home() / "penny-wakeword"))


def cut(audio):
    """From just before the first loud part to just after the last one."""
    size = RATE // 100
    n = len(audio) // size
    db = 20 * np.log10(np.sqrt(np.mean(audio[: n * size].reshape(n, size) ** 2, axis=1)) + 1e-6)
    db = np.convolve(db, np.ones(5) / 5, mode="same")
    noise, top = np.percentile(db, 15), np.percentile(db, 97)
    loud = np.flatnonzero(db > max(noise + 6, noise + 0.3 * (top - noise), top - 20))
    if len(loud) == 0:
        return None
    # the longest stretch without a gap of more than 0.35 s: a cough or a door is not part of it
    parts = np.split(loud, np.flatnonzero(np.diff(loud) > 35) + 1)
    best = max(parts, key=len)
    if not 25 <= best[-1] - best[0] <= 160:
        return None
    return audio[max(0, (best[0] - 8) * size): (best[-1] + 5) * size]


def main():
    groups = defaultdict(list)
    for f in sorted((WORK / "real_raw").glob("*.wav")):
        person, _, style = f.stem.split("_")
        groups[person, style].append(f)
    for d in ("real_positives", "real_test", "features_real"):
        shutil.rmtree(WORK / d, ignore_errors=True)
    for d in ("real_positives", "real_test"):
        (WORK / d).mkdir()
    counts, skipped, turn = defaultdict(lambda: [0, 0]), [], defaultdict(int)
    for (person, _style), files in sorted(groups.items()):
        for f in files:
            audio, rate = soundfile.read(f, dtype="float32")
            assert rate == RATE, f
            clip = cut(audio)
            if clip is None:
                skipped.append(f.name)
                continue
            turn[person] += 1
            if turn[person] % 4 == 0:
                shutil.copy(f, WORK / "real_test" / f.name)
                counts[person][1] += 1
            else:
                soundfile.write(WORK / "real_positives" / f.name, clip, RATE, subtype="PCM_16")
                counts[person][0] += 1
                print(f"{f.name}: {len(clip) / RATE:.2f} s")
    for person, (train, test) in counts.items():
        print(f"{person}: {train} to train on, {test} kept apart")
    if skipped:
        print("not usable:", ", ".join(skipped))


if __name__ == "__main__":
    main()
