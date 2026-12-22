# Hey Penny wake word

`hey_penny.tflite` + `hey_penny.json` are a microWakeWord model. View Assist copies them into
`/share/assist_satellite/wakewords/custom/microwakeword/` when Home Assistant starts.

**v4 (2026-12-22)** is trained on 19 real recordings from the wall's microphone (one speaker so far) on top of the
computer voices, plus 7,000 clips of sound-alikes ("how's it going", "hey Danny"), and pushed harder against false
wakes: `penny/wakeword/train_with_recordings.py` with `STRICT=60`.

| | real recordings heard | false wakes / hour (15 h of dinner parties) | computer voices, normal pace | computer voices, very fast |
|---|---|---|---|---|
| v2 at 0.80 | 9 of 20 | 0.60 | 99% | 63% |
| v2 at 0.90 | 8 of 20 | 0.27 | 96% | 60% |
| **v4 at 0.95 (shipped)** | **19 of 20** | **0.07** | 91% | 38% |

v4 learned from those recordings. Four sister models that each left out a quarter of them heard 19 of 20 at the same
cutoff, so it does carry over to new recordings of the same person, but at 0.93 false wakes an hour on average: runs differ, so
always score the one that ships. In the 5 hours of audio not used to choose it, v4 had none above 0.90. It never woke to the
same recordings played backwards, so it learned the words and not just the voice.

People who haven't recorded are heard a little less than before, mostly when they say it very fast. More recordings
("Hey Penny, practice your name") fix that. The live cutoff is `number.penny_wake_word_1_sensitivity` in Home Assistant.
