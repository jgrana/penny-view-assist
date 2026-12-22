#!/usr/bin/env bash
# Train a microWakeWord model for "Hey Penny" (Google Colab GPU runtime, or a Mac).
# Adapted from microWakeWord's basic_training_notebook.ipynb (OHF-Voice/micro-wake-word),
# updated for the repackaged piper-sample-generator 3.x.
#
#   In a Colab cell:
#     !wget -qO train.sh https://raw.githubusercontent.com/jgrana/penny-view-assist/main/penny/wakeword/train_hey_penny.sh && bash train.sh
#   On a Mac (Apple silicon): see train_on_mac.sh, which sets WORK and a Python 3.11 venv.
#
# Output: $WORK/out/hey_penny.tflite and hey_penny.json.
# Every step is skipped when its output already exists, so a rerun resumes.
# Training data mixes datasets with non-commercial licenses: personal use only.
set -euo pipefail
STEPS="${STEPS:-30000}"
WORK="${WORK:-/content/penny_ww}"
mkdir -p "$WORK" && cd "$WORK"
say() { echo; echo "===== [penny] $* ($(date +%H:%M:%S))"; }

say "1/7 install"
if [ ! -f .installed ]; then
  pip -q install 'git+https://github.com/whatsnowplaying/audio-metadata@d4ebb238e6a401bb1a5aaaac60c9e2b3cb30929f'
  [ -d microWakeWord ] || git clone -q https://github.com/kahrendt/microWakeWord
  pip -q install -e ./microWakeWord 'datasets<4' soundfile
  [ -d piper-sample-generator ] || git clone -q https://github.com/rhasspy/piper-sample-generator
  pip -q install --no-deps ./piper-sample-generator
  pip -q install piper-tts==1.3.0 webrtcvad 'setuptools<81' tensorboard  # webrtcvad imports pkg_resources; training logs to TensorBoard
  curl -sfL -o piper-sample-generator/models/en_US-libritts_r-medium.pt \
    https://github.com/rhasspy/piper-sample-generator/releases/download/v2.0.0/en_US-libritts_r-medium.pt
  touch .installed
fi
# The sample generator needs torch.jit.script and torchaudio's old I/O, both gone in newer
# releases, so pin torch 2.8 (Colab ships a newer torch; a Mac venv ships none).
python3 -c "import torch, torchaudio, sys; sys.exit(0 if torch.__version__.startswith('2.8') else 1)" 2>/dev/null \
  || pip -q install 'torch==2.8.*' 'torchaudio==2.8.*'
# piper_train (the generator's model code) lives in the repo, not in the installed package
export PYTHONPATH="$WORK/piper-sample-generator:${PYTHONPATH:-}"
GEN="python3 -m piper_sample_generator --model piper-sample-generator/models/en_US-libritts_r-medium.pt --batch-size 100 --max-speakers 800"

say "2/7 wake word samples"
gen() { # text count dir [extra generator args...]
  local text="$1" count="$2" dir="$3"; shift 3
  if [ ! -d "$dir" ] || [ "$(ls "$dir" | wc -l)" -lt "$count" ]; then
    rm -rf "$dir"; $GEN "$text" --max-samples "$count" --output-dir "$dir" "$@"
  fi
}
# People say the wake word fast and run it together ("heypenny"), so half the
# samples use quicker speaking rates and casual spellings.
FAST="--length-scales 0.6 0.7 0.8 0.9 --noise-scales 0.667 0.8 1.0 1.2 --noise-scale-ws 0.6 0.8 1.0"
gen "hey penny" 6000 pos_a
gen "hey, penny!" 2000 pos_b
gen "hey penny." 2000 pos_c
gen "hey penny?" 1000 pos_d
gen "hey penny" 4000 pos_e $FAST
gen "heypenny" 2000 pos_f $FAST
gen "hay penny" 1500 pos_g $FAST
gen "hey pennie" 1500 pos_h $FAST
mkdir -p positives
for d in pos_a pos_b pos_c pos_d pos_e pos_f pos_g pos_h; do for f in $d/*.wav; do t="positives/${d}_$(basename "$f")"; [ -e "$t" ] || cp "$f" "$t"; done; done
echo "positives: $(ls positives | wc -l)"

say "3/7 sound-alike negatives (so 'Hey Jenny' or 'every penny' don't wake her)"
mkdir -p adversarial
i=0
for t in "penny" "hey jenny" "hey benny" "hey kenny" "hey honey" "hey pen" "hey any" "hey many" \
         "happy" "hey penne" "hey jarvis" "every penny" "a penny for your thoughts" "hey there" \
         "hey peggy" "hey betty" "hey eddie" "pretty penny" "hey" "spinning"; do
  i=$((i+1)); gen "$t" 150 "adv_$i"
  for f in adv_$i/*.wav; do t="adversarial/adv${i}_$(basename "$f")"; [ -e "$t" ] || cp "$f" "$t"; done
done
echo "adversarial: $(ls adversarial | wc -l)"

say "4/7 background audio (room echoes, noise, music)"
python3 - <<'PY'
import os
from pathlib import Path
import numpy as np, scipy.io.wavfile, datasets
from tqdm import tqdm
if not os.path.exists("mit_rirs"):
    os.mkdir("mit_rirs")
    ds = datasets.load_dataset("davidscripka/MIT_environmental_impulse_responses", split="train", streaming=True)
    for row in tqdm(ds):
        name = row["audio"]["path"].split("/")[-1]
        scipy.io.wavfile.write(os.path.join("mit_rirs", name), 16000, (row["audio"]["array"] * 32767).astype(np.int16))
def convert(src_glob, out):
    if os.path.exists(out) and os.listdir(out): return
    os.makedirs(out, exist_ok=True)
    files = [str(p) for p in Path(".").glob(src_glob)]
    d = datasets.Dataset.from_dict({"audio": files}).cast_column("audio", datasets.Audio(sampling_rate=16000))
    for row in tqdm(d):
        name = Path(row["audio"]["path"]).stem + ".wav"
        scipy.io.wavfile.write(os.path.join(out, name), 16000, (row["audio"]["array"] * 32767).astype(np.int16))
# AudioSet now ships as parquet shards (~700 MB each); one shard is plenty of background noise.
if not (os.path.exists("audioset_16k") and os.listdir("audioset_16k")):
    os.makedirs("audioset", exist_ok=True)
    shard = "audioset/bal_train_09.parquet"
    if not os.path.exists(shard):
        os.system(f"curl -sfL -o {shard} https://huggingface.co/datasets/agkphysics/AudioSet/resolve/main/data/bal_train/09.parquet")
    # Decode directly: the shard's metadata needs datasets>=4, which microWakeWord can't use.
    import io, math, pyarrow.parquet as pq, soundfile as sf
    from scipy.signal import resample_poly
    t = pq.read_table(shard)
    col = "audio" if "audio" in t.column_names else next(c for c in t.column_names if "audio" in c or "flac" in c)
    os.makedirs("audioset_16k", exist_ok=True)
    for i, a in enumerate(tqdm(t.column(col).to_pylist())):
        try:
            data, sr = sf.read(io.BytesIO(a["bytes"]), dtype="float32", always_2d=True)
        except Exception:
            continue
        data = data.mean(axis=1)
        if sr != 16000:
            g = math.gcd(int(sr), 16000)
            data = resample_poly(data, 16000 // g, int(sr) // g)
        scipy.io.wavfile.write(f"audioset_16k/as_{i}.wav", 16000, (np.clip(data, -1, 1) * 32767).astype(np.int16))
if not os.path.exists("fma/fma_small"):
    os.makedirs("fma", exist_ok=True)
    os.system("curl -sfL -o fma/fma_xs.zip https://huggingface.co/datasets/mchl914/fma_xsmall/resolve/main/fma_xs.zip && cd fma && unzip -q fma_xs.zip")
convert("fma/fma_small/**/*.mp3", "fma_16k")
print("rirs", len(os.listdir("mit_rirs")), "audioset", len(os.listdir("audioset_16k")), "fma", len(os.listdir("fma_16k")))
PY

say "5/7 augment and build features"
python3 - <<'PY'
import os
from mmap_ninja.ragged import RaggedMmap
from microwakeword.audio.augmentation import Augmentation
from microwakeword.audio.clips import Clips
from microwakeword.audio.spectrograms import SpectrogramGeneration
augmenter = Augmentation(
    augmentation_duration_s=3.2,
    augmentation_probabilities={"SevenBandParametricEQ": 0.1, "TanhDistortion": 0.1, "PitchShift": 0.1,
        "BandStopFilter": 0.1, "AddColorNoise": 0.1, "AddBackgroundNoise": 0.75, "Gain": 1.0, "RIR": 0.5},
    impulse_paths=["mit_rirs"], background_paths=["fma_16k", "audioset_16k"],
    background_min_snr_db=-5, background_max_snr_db=10, min_jitter_s=0.195, max_jitter_s=0.205)
def build(src, out_root, train_rep):
    if os.path.exists(os.path.join(out_root, "testing")): return
    clips = Clips(input_directory=src, file_pattern="*.wav", max_clip_duration_s=None,
                  remove_silence=False, random_split_seed=10, split_count=0.1)
    for split, name, rep, slide in (("training", "train", train_rep, 10), ("validation", "validation", 1, 10), ("testing", "test", 1, 1)):
        d = os.path.join(out_root, split); os.makedirs(d, exist_ok=True)
        spec = SpectrogramGeneration(clips=clips, augmenter=augmenter, slide_frames=slide, step_ms=10)
        RaggedMmap.from_generator(out_dir=os.path.join(d, "wakeword_mmap"),
            sample_generator=spec.spectrogram_generator(split=name, repeat=rep), batch_size=100, verbose=True)
build("positives", "features_positive", 3)
# Real family recordings (optional), from "Hey Penny, practice your name": see prepare_recordings.py
if os.path.isdir("real_positives") and len(os.listdir("real_positives")) >= 10:
    build("real_positives", "features_real", 20)
build("adversarial", "features_adversarial", 1)
PY

say "6/7 negative datasets (speech, dinner party, no speech)"
mkdir -p negative_datasets
for f in dinner_party dinner_party_eval no_speech speech; do
  if [ ! -d "negative_datasets/$f" ]; then
    curl -sfL -o "negative_datasets/$f.zip" "https://huggingface.co/datasets/kahrendt/microwakeword/resolve/main/$f.zip"
    unzip -q "negative_datasets/$f.zip" -d negative_datasets && rm "negative_datasets/$f.zip"
  fi
done

say "7/7 train ($STEPS + $((STEPS / 3)) steps) and convert to a streaming model"
python3 - <<PY
import os, yaml
neg = lambda d, w, trunc="random": {"features_dir": d, "sampling_weight": w, "penalty_weight": 1.0, "truth": False, "truncation_strategy": trunc, "type": "mmap"}
config = {
  "window_step_ms": 10, "train_dir": "trained_models/hey_penny",
  "features": [
    {"features_dir": "features_positive", "sampling_weight": 2.0, "penalty_weight": 1.0, "truth": True, "truncation_strategy": "truncate_start", "type": "mmap"},
    neg("features_adversarial", 4.0, "truncate_start"),
    *([{"features_dir": "features_real", "sampling_weight": 3.0, "penalty_weight": 1.5, "truth": True, "truncation_strategy": "truncate_start", "type": "mmap"}] if os.path.isdir("features_real") else []),
    neg("negative_datasets/speech", 10.0), neg("negative_datasets/dinner_party", 10.0),
    neg("negative_datasets/no_speech", 5.0), neg("negative_datasets/dinner_party_eval", 0.0, "split"),
  ],
  # two stages: learn fast, then settle with a lower learning rate; SpecAugment masks help
  # the model cope with real rooms and microphones
  "training_steps": [$STEPS, $((STEPS / 3))], "positive_class_weight": [1, 1], "negative_class_weight": [20, 20],
  "learning_rates": [0.001, 0.0001], "batch_size": 128,
  "time_mask_max_size": [5, 5], "time_mask_count": [2, 2], "freq_mask_max_size": [5, 5], "freq_mask_count": [2, 2],
  "eval_step_interval": 500, "clip_duration_ms": 1500,
  "target_minimization": 0.9, "minimization_metric": None, "maximization_metric": "average_viable_recall",
}
yaml.dump(config, open("training_parameters.yaml", "w"))
PY
python3 -m microwakeword.model_train_eval --training_config=training_parameters.yaml \
  --train 1 --restore_checkpoint 1 --test_tf_nonstreaming 0 --test_tflite_nonstreaming 0 \
  --test_tflite_nonstreaming_quantized 0 --test_tflite_streaming 0 --test_tflite_streaming_quantized 1 \
  --use_weights best_weights mixednet --pointwise_filters "64,64,64,64" --repeat_in_block "1, 1, 1, 1" \
  --mixconv_kernel_sizes '[5], [7,11], [9,15], [23]' --residual_connection "0,0,0,0" \
  --first_conv_filters 32 --first_conv_kernel_size 5 --stride 3 2>&1 | tee train.log | grep -v "^[0-9]*/[0-9]* \[" || true

mkdir -p out
cp trained_models/hey_penny/tflite_stream_state_internal_quant/stream_state_internal_quant.tflite out/hey_penny.tflite
cat > out/hey_penny.json <<'J'
{
  "type": "micro",
  "wake_word": "Hey Penny",
  "author": "Grana family (trained with microWakeWord)",
  "website": "https://github.com/jgrana/penny-view-assist",
  "model": "hey_penny.tflite",
  "trained_languages": ["en"],
  "version": 2,
  "micro": {
    "probability_cutoff": 0.97,
    "feature_step_size": 10,
    "sliding_window_size": 5,
    "tensor_arena_size": 30000,
    "minimum_esphome_version": "2024.7.0"
  }
}
J
say "done"
ls -la out
grep -iE "false accepts per hour|recall|cutoff" train.log | tail -20 || true
