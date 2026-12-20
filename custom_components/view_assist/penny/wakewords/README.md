# Hey Penny wake word

`hey_penny.tflite` + `hey_penny.json` are a microWakeWord model trained by
`penny/wakeword/train_hey_penny.sh` (v2, 2026-12-20, on the Mac Studio: 11k synthetic
samples, 30k + 10k steps, SpecAugment). View Assist copies them into
`/share/assist_satellite/wakewords/custom/microwakeword/` when Home Assistant starts.

Streaming test (noisy augmented clips; dinner-party audio for false wakes):

| cutoff | missed | false wakes / hour |
|---|---|---|
| 0.96 | 22% | 0.19 |
| **0.90 (shipped)** | ~16% | ~0.37 |
| 0.83 | 14% | 0.56 |
| 0.72 | 11% | 0.94 |

Tune live from Home Assistant with the satellite's wake word sensitivity. To retrain with
real recordings of the family saying "Hey Penny", add them to the positives folder.
