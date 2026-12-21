#!/usr/bin/env bash
# Offline smoke test. Use --host or --docker to select the Verilator backend.
set -euo pipefail
cd "$(dirname "$0")"
ffmpeg=${FFMPEG:-ffmpeg}
command -v "$ffmpeg" >/dev/null || { echo "Set FFMPEG to an FFmpeg executable with AV1 support" >&2; exit 1; }
./tests/simulate.sh "$@"
python3 -B host/validate.py build/sim/result.envelopes --frame-id 0x34567890ffff0000 --ffmpeg "$ffmpeg"
python3 -B linux/smoke.py
