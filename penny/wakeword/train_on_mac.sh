#!/usr/bin/env bash
# Run train_hey_penny.sh on an Apple-silicon Mac in its own Python 3.11 venv (needs uv).
#   bash train_on_mac.sh            # runs in ~/penny-wakeword, log in ~/penny-wakeword/train.out
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
export WORK="${WORK:-$HOME/penny-wakeword}"
mkdir -p "$WORK" && cd "$WORK"
[ -d .venv ] || uv venv --seed -q -p 3.11 .venv
source .venv/bin/activate
export PYTORCH_ENABLE_MPS_FALLBACK=1
bash "$HERE/train_hey_penny.sh"
