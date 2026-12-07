#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 2 && $# != 3 ]] || [[ $# == 3 && "$3" != strips && "$3" != wide ]]; then
    printf 'Usage: %s PRORES_FIXTURE OUTPUT_DIR [strips|wide]\n' "$0" >&2
    exit 2
fi
lanes=${PRORES_DECODER_LANES:-2}
if [[ "$lanes" != 2 && "$lanes" != 3 ]]; then
    printf '%s\n' 'PRORES_DECODER_LANES must be 2 or 3' >&2
    exit 2
fi
direct_stream=${PRORES_DIRECT_STREAM:-1}
if [[ "$direct_stream" != 0 && "$direct_stream" != 1 ]]; then
    printf '%s\n' 'PRORES_DIRECT_STREAM must be 0 or 1' >&2
    exit 2
fi
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source="$board/../scu200/source"
coverage="$source/tests/codec-coverage"
fixture=$(realpath -e -- "$1")
output=$(realpath -m -- "$2")
mkdir -- "$output"
export PYTHONDONTWRITEBYTECODE=1
python3 "$coverage/avc_fixture.py" generate "$fixture/scaled.nv12" "$output"
python3 - "$fixture" "$output" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

fixture, output = map(Path, sys.argv[1:])
manifest = json.loads((fixture / "manifest.json").read_text())
data = (fixture / "input.prores").read_bytes()
if hashlib.sha256(data).hexdigest() != manifest["input_sha256"]:
    raise ValueError("ProRes fixture hash mismatch")
offset = 0
for index, packet in enumerate(manifest["access_units"]):
    end = offset + packet["size"]
    if packet["offset"] != offset or not offset < end <= len(data):
        raise ValueError("Invalid ProRes packet boundary")
    (output / f"packet-{index:02d}.prores").write_bytes(data[offset:end])
    offset = end
if not offset or offset != len(data):
    raise ValueError("Incomplete ProRes fixture")
PY

flags=()
cflags="-I$coverage"
if [[ -n "${3:-}" ]]; then
    flags+=(-GAVC_STRIPS=1)
    cflags+=" -DSTRIP_TEST"
fi
if [[ "${3:-}" == wide ]]; then
    flags+=(-GAVC_WIDE=1 -GTRACE_BLOCK=1)
    cflags+=" -DPACKED_TEST"
fi
verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-3}" \
    --top-module prores_transcode_axi -GAVC_PCM_OUTPUT=1 -GDIRECT_STREAM="$direct_stream" -GREAD_CLEAR=0 \
    -GPARALLEL_PASSES=1 -GDECODER_LANES="$lanes" -GPROFILE_ACTIVITY=1 \
    "${flags[@]}" --Mdir "$output/obj" -CFLAGS "$cflags" \
    "$source"/rtl/{common,prores}/*.sv "$source"/rtl/avc/{avc_pcm,avc_pcm_encode_wide,avc_run_pack_wide}.sv "$board/prores_avc_tb.cpp" \
    > "$output/build.log" 2>&1

inputs=()
for packet in "$output"/packet-*.prores; do
    inputs+=("$packet" "${packet%.prores}.h264")
done
"$output/obj/Vprores_transcode_axi" "$output/input.pcm" "$output/capture.h264" "${inputs[@]}" | tee "$output/replay.log"
cmp "$output/reference.h264" "$output/capture.h264"
ffmpeg -nostdin -v error -xerror -threads 2 -c:v h264 -i "$output/capture.h264" \
    -pix_fmt nv12 -f rawvideo "$output/decoded.nv12"
cmp "$fixture/scaled.nv12" "$output/decoded.nv12"
printf '%s\n' 'AVC output and stock-decoded 1080p pixels matched'
