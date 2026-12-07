#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 1 && $# != 2 ]]; then
    printf 'Usage: %s OUTPUT_DIR [1080P_NV12]\n' "$0" >&2
    exit 2
fi
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source="$board/../scu200/source"
coverage="$source/tests/codec-coverage"
output=$(realpath -m -- "$1")
mkdir -- "$output"
export PYTHONDONTWRITEBYTECODE=1
if [[ $# == 2 ]]; then
    raster=$(realpath -e -- "$2")
else
    temporary=$(mktemp -d)
    trap 'rm -r -- "$temporary"' EXIT
    (cd "$temporary" && python3 "$source/tests/make_raster.py")
    mv -- "$temporary/scaled.nv12" "$output/source.nv12"
    raster="$output/source.nv12"
    # Force Annex B emulation-prevention cases in both formats.
    python3 - "$raster" <<'PY'
from pathlib import Path
import sys

with Path(sys.argv[1]).open("r+b") as frame:
    frame.write(bytes.fromhex("000001000003000002000000"))
PY
fi
python3 "$coverage/avc_fixture.py" generate "$raster" "$output"
python3 "$board/hevc_pcm_fixture.py" "$output/input.pcm" "$output/reference.hevc"

verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-3}" \
    --top-module avc_hevc_pcm --Mdir "$output/obj" \
    "$source/rtl/avc/avc_pcm.sv" "$source/rtl/hevc/hevc_pcm_encode.sv" \
    "$board/avc_hevc_pcm.sv" "$board/avc_hevc_tb.cpp" > "$output/build.log" 2>&1

"$output/obj/Vavc_hevc_pcm" "$output/reference.hevc" "$output/capture.hevc" \
    "$output"/packet-*.h264 | tee "$output/replay.log"
cmp "$output/reference.hevc" "$output/capture.hevc"
ffmpeg -nostdin -v error -xerror -threads 2 -c:v hevc -i "$output/capture.hevc" \
    -pix_fmt nv12 -f rawvideo "$output/decoded.nv12"
cmp "$raster" "$output/decoded.nv12"
printf '%s\n' 'HEVC output and stock-decoded 1080p pixels matched'
