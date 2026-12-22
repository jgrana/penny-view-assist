"""Train "Hey Penny" on the family's own recordings, on top of the computer voices. Run by hand on the Mac.

    cd ~/penny-wakeword && source .venv/bin/activate          # after train_on_mac.sh has run once
    python train_with_recordings.py prepare                   # clips and shared features (once per batch of recordings)
    python train_with_recordings.py train 0                   # leaves out every 4th recording, starting at 0 (0 to 3)
    python train_with_recordings.py train all                 # the one to ship: learns from all of them
    python train_with_recordings.py score                     # every model so far, next to the one in use

With few recordings, the four partial models give an honest answer: each recording is scored by a model that never
heard it. Work happens in real_work/ and real_runs/; recordings come from real_raw/ (see receive_recordings.py).
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile
from prepare_recordings import cut
from scipy.signal import resample_poly

HERE = Path(__file__).resolve().parent
WORK = Path(os.environ.get("WORK", Path.home() / "penny-wakeword"))
AREA, RUNS = WORK / "real_work", WORK / os.environ.get("RUNS", "real_runs")
CURRENT = HERE.parents[1] / "custom_components/view_assist/penny/wakewords/hey_penny.tflite"
RATE, FOLDS, STEPS = 16000, 4, int(os.environ.get("STEPS", 20000))
STRICT = float(os.environ.get("STRICT", 20))  # how much a false wake counts against a missed one while training
CUTOFFS = (0.7, 0.8, 0.9, 0.95, 0.97, 0.98, 0.985, 0.99)

# What people say at home that begins or sounds like it, phone calls included
SOUND_ALIKES = (
    "how's it going", "hey how's it going", "hey how are you", "hi I'm calling", "hey man", "hey buddy", "hey can I", "hey any news",
    "hey then", "hey when", "hey Danny", "hey Jenny", "hey Ben", "hey Alex", "hey Steph", "hey Daisy", "hey mommy", "hey daddy",
    "hey baby", "many", "any", "eighty", "a penny", "Jenny", "plenty", "twenty", "happening", "hey pal", "okay then",
    "alright take care", "thank you so much", "hey what's happening", "heavy", "hey petty", "hey pasta",
)


def recordings():
    return sorted((WORK / "real_raw").glob("*.wav"))


def held_out(fold):
    return [] if fold == "all" else recordings()[int(fold)::FOLDS]


def generator(source, repeat, slide):
    from microwakeword.audio.augmentation import Augmentation
    from microwakeword.audio.clips import Clips
    from microwakeword.audio.spectrograms import SpectrogramGeneration

    augmenter = Augmentation(
        augmentation_duration_s=3.2,
        augmentation_probabilities={"SevenBandParametricEQ": 0.2, "TanhDistortion": 0.1, "PitchShift": 0.15, "BandStopFilter": 0.1,
                                    "AddColorNoise": 0.1, "AddBackgroundNoise": 0.75, "Gain": 1.0, "RIR": 0.5},
        impulse_paths=[str(WORK / "mit_rirs")], background_paths=[str(WORK / "fma_16k"), str(WORK / "audioset_16k")],
        background_min_snr_db=-5, background_max_snr_db=15, min_jitter_s=0.195, max_jitter_s=0.205)
    clips = Clips(input_directory=str(source), file_pattern="*.wav", max_clip_duration_s=None, remove_silence=False)
    return SpectrogramGeneration(clips=clips, augmenter=augmenter, slide_frames=slide, step_ms=10).spectrogram_generator(repeat=repeat)


def features(source, out, repeat, slide=10):
    from mmap_ninja.ragged import RaggedMmap

    target = out / "training" / "wakeword_mmap"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    RaggedMmap.from_generator(out_dir=str(target), sample_generator=generator(source, repeat, slide), batch_size=100, verbose=False)


def prepare():
    shutil.rmtree(AREA / "clips", ignore_errors=True)
    (AREA / "clips").mkdir(parents=True)
    for f in recordings():
        audio, rate = soundfile.read(f, dtype="float32")
        assert rate == RATE, f
        clip = cut(audio)
        print(f.name, "not usable" if clip is None else f"{len(clip) / RATE:.2f} s")
        if clip is not None:
            soundfile.write(AREA / "clips" / f.name, clip, RATE, subtype="PCM_16")
    # more sound-alikes, from the same voices as the rest
    alike = AREA / "alike"
    if not alike.exists():
        env = {**os.environ, "PYTHONPATH": str(WORK / "piper-sample-generator"), "PYTORCH_ENABLE_MPS_FALLBACK": "1"}
        for n, text in enumerate(SOUND_ALIKES):
            subprocess.run(
                [sys.executable, "-m", "piper_sample_generator", text, "--model", "piper-sample-generator/models/en_US-libritts_r-medium.pt",
                 "--batch-size", "100", "--max-speakers", "800", "--max-samples", "200", "--output-dir", str(AREA / f"alike_{n}"),
                 "--length-scales", "0.6", "0.8", "1.0"], cwd=WORK, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        alike.mkdir()
        for n in range(len(SOUND_ALIKES)):
            for f in (AREA / f"alike_{n}").glob("*.wav"):
                f.rename(alike / f"{n}_{f.name}")
            shutil.rmtree(AREA / f"alike_{n}")
    features(alike, AREA / "features_alike", 2)
    # the computer voices of the model in use (v2): without the sped-up ones, which made v3 wake falsely
    plain = AREA / "plain"
    if not plain.exists():
        plain.mkdir()
        for f in (WORK / "positives").glob("pos_[a-d]_*.wav"):
            (plain / f.name).symlink_to(f)
    features(plain, AREA / "features_plain", 2)
    print("ready")


def train(fold):
    run = RUNS / str(fold)
    shutil.rmtree(run, ignore_errors=True)
    clips = run / "clips"
    clips.mkdir(parents=True)
    out = {f.name for f in held_out(fold)}
    for f in sorted((AREA / "clips").glob("*.wav")):
        if f.name in out:
            continue
        audio, _ = soundfile.read(f, dtype="float32")
        for name, up, down in (("", 1, 1), ("quick_", 9, 10), ("slow_", 11, 10)):
            soundfile.write(clips / f"{name}{f.name}", np.clip(resample_poly(audio, up, down), -1, 1), RATE, subtype="PCM_16")
    count = len(list(clips.glob("*.wav")))
    features(clips, run / "features_real", max(1, 3000 // count))

    def data(folder, weight, truth=False, trunc="truncate_start", penalty=1.0):
        return {"features_dir": str(folder), "sampling_weight": weight, "penalty_weight": penalty, "truth": truth,
                "truncation_strategy": trunc, "type": "mmap"}

    import yaml

    neg = WORK / "negative_datasets"
    config = {
        "window_step_ms": 10, "train_dir": str(run / "model"),
        "features": [
            data(AREA / "features_plain", 2.0, True), data(run / "features_real", 3.0, True),
            data(WORK / "features_positive", 0.0, True),  # its validation and test clips
            data(WORK / "features_adversarial", 3.0), data(AREA / "features_alike", 4.0),
            data(neg / "speech", 10.0, trunc="random"), data(neg / "dinner_party", 10.0, trunc="random"),
            data(neg / "no_speech", 5.0, trunc="random"), data(neg / "dinner_party_eval", 0.0, trunc="split"),
        ],
        "training_steps": [STEPS, STEPS // 2], "positive_class_weight": [1, 1], "negative_class_weight": [STRICT, STRICT],
        "learning_rates": [0.001, 0.0001], "batch_size": 128,
        "time_mask_max_size": [5, 5], "time_mask_count": [2, 2], "freq_mask_max_size": [5, 5], "freq_mask_count": [2, 2],
        "eval_step_interval": 500, "clip_duration_ms": 1500,
        "target_minimization": 0.9, "minimization_metric": None, "maximization_metric": "average_viable_recall",
    }
    (run / "config.yaml").write_text(yaml.dump(config))
    subprocess.run(
        [sys.executable, "-m", "microwakeword.model_train_eval", f"--training_config={run / 'config.yaml'}", "--train", "1",
         "--restore_checkpoint", "0", "--test_tf_nonstreaming", "0", "--test_tflite_nonstreaming", "0",
         "--test_tflite_nonstreaming_quantized", "0", "--test_tflite_streaming", "0", "--test_tflite_streaming_quantized", "1",
         "--use_weights", "best_weights", "mixednet", "--pointwise_filters", "64,64,64,64", "--repeat_in_block", "1, 1, 1, 1",
         "--mixconv_kernel_sizes", "[5], [7,11], [9,15], [23]", "--residual_connection", "0,0,0,0", "--first_conv_filters", "32",
         "--first_conv_kernel_size", "5", "--stride", "3"], cwd=WORK, check=True)
    shutil.copy(run / "model/tflite_stream_state_internal_quant/stream_state_internal_quant.tflite", run / "hey_penny.tflite")
    print("done", fold)


def false_wakes(model_path):
    """Wakes per hour in 15 hours of dinner parties, at each cutoff, with the satellite's window and pause."""
    from microwakeword.inference import Model
    from mmap_ninja.ragged import RaggedMmap

    fired, hours = np.zeros(len(CUTOFFS)), 0.0
    for d in sorted((WORK / "negative_datasets/dinner_party_eval").glob("*/*_mmap")):
        mmap = RaggedMmap(str(d))
        for i in range(len(mmap)):
            model = Model(str(model_path))
            p = np.asarray(model.predict_spectrogram(mmap[i]), dtype=np.float32).reshape(-1)
            mean = np.convolve(p, np.ones(5) / 5, mode="valid")
            hours += len(mmap[i]) * 0.01 / 3600
            step = model.input_feature_slices * 0.01
            for k, c in enumerate(CUTOFFS):
                last = -1e9
                for at in np.flatnonzero(mean > c) * step:
                    if at - last > 2:
                        fired[k] += 1
                    last = at
    return (fired / hours).round(2).tolist()


def score():
    from microwakeword.inference import Model
    from score_recordings import load
    from score_recordings import score as listen

    def heard(path, files):
        rng = np.random.default_rng(3)
        return {f.name: round(listen(Model(str(path)), load(f), 0, rng), 3) for f in files}

    result = {"cutoffs": CUTOFFS, "in use": {"scores": heard(CURRENT, recordings()), "false wakes per hour": false_wakes(CURRENT)}}
    folds = [k for k in range(FOLDS) if (RUNS / str(k) / "hey_penny.tflite").exists()]
    if len(folds) == FOLDS:
        got, wakes = {}, []
        for k in folds:
            path = RUNS / str(k) / "hey_penny.tflite"
            got |= heard(path, held_out(k))
            wakes.append(false_wakes(path))
        result["new, on recordings it never heard"] = {"scores": got, "false wakes per hour": np.mean(wakes, axis=0).round(2).tolist()}
    if (path := RUNS / "all/hey_penny.tflite").exists():
        result["new, trained on all"] = {"scores": heard(path, recordings()), "false wakes per hour": false_wakes(path)}
    for name, r in result.items():
        if name == "cutoffs":
            continue
        s = np.array(list(r["scores"].values()))
        print(f"\n{name} ({len(s)} recordings)")
        for c, w in zip(CUTOFFS, r["false wakes per hour"], strict=True):
            print(f"  cutoff {c:.3f}: heard {np.sum(s > c)} of {len(s)}, false wakes {w} an hour")
        print("  missed most:", ", ".join(f"{k.split('_')[-1][:-4]} {v}" for k, v in sorted(r["scores"].items(), key=lambda x: x[1])[:6]))
    (RUNS / "scores.json").write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    if sys.argv[1] == "train":
        train(sys.argv[2])
    else:
        {"prepare": prepare, "score": score}[sys.argv[1]]()
