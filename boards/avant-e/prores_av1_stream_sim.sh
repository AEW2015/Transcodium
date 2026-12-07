#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 3 ]]; then
    printf 'Usage: %s prores_av1_stream|prores_av1_superspeed|prores_av1_buffered3|prores_av1_buffered3_diag|prores_av1_fast_ingress|prores_av1_burst|prores_av1_burst_batch FIXTURE OUTPUT\n' "$0" >&2
    exit 2
fi
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
rtl="$board/../scu200/source/rtl"
fixture=$(realpath -e -- "$2")
output=$(realpath -m -- "$3")
diag_flags=()
case "$1" in
    prores_av1_stream) flag="-GPRORES_AV1=1'b1"; words=128 ;;
    prores_av1_superspeed) flag="-GPRORES_AV1_SUPERSPEED=1'b1"; words=256 ;;
    prores_av1_buffered3) flag="-GPRORES_AV1_BUFFERED3=1'b1"; words=256 ;;
    prores_av1_buffered3_diag)
        flag="-GPRORES_AV1_BUFFERED3_DIAG=1'b1"; words=256
        diag_flags=(-CFLAGS -DAV1_DIAG_TEST "$board/avant_prores_av1_diag.sv")
        ;;
    prores_av1_fast_ingress)
        flag="-GPRORES_AV1_FAST_INGRESS=1'b1"; words=256
        diag_flags=(-CFLAGS -DAV11_COMPACT_TEST)
        ;;
    prores_av1_burst)
        flag="-GPRORES_AV1_BURST=1'b1"; words=256
        diag_flags=(-CFLAGS -DAV11_COMPACT_TEST)
        ;;
    prores_av1_burst_batch)
        flag="-GPRORES_AV1_BURST_BATCH=1'b1"; words=256
        diag_flags=(-CFLAGS -DAV11_COMPACT_TEST)
        ;;
    *) printf 'Unknown ProRes AV1 profile %s\n' "$1" >&2; exit 2 ;;
esac
slow_link=${AVANT_AV11_SLOW_LINK:-0}
if [[ $slow_link != 0 && $slow_link != 1 ]]; then
    printf '%s\n' 'AVANT_AV11_SLOW_LINK must be 0 or 1' >&2
    exit 2
fi
mkdir -- "$output"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$board" python3 - "$fixture" "$output" <<'PY'
from pathlib import Path
import sys
from stream_replay import load_fixture

fixture, output = map(Path, sys.argv[1:])
for index, (source, expected) in enumerate(load_fixture(fixture, "prores_av1_stream")):
    (output / f"picture-{index:06d}.prores").write_bytes(source)
    (output / f"picture-{index:06d}.obu").write_bytes(expected)
PY

verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-3}" \
    --top-module avant_prores_stream "$flag" -CFLAGS "-DUSB_PACKET_WORDS=$words -DAV11_SLOW_LINK=$slow_link" --Mdir "$output/obj" \
    "${diag_flags[@]}" \
    "$board"/{avant_prores_avc_fast,avant_stream_mailbox,stream_run_pack}.sv "$rtl"/prores/*.sv \
    "$rtl"/common/{color_hd_spatial,entropy_step,nv12_down2,pitched_picture_io,pitched_word_ddr,picture_banks,scale_encode_hd,tile_bytes,tile_size_counter}.sv \
    "$rtl"/avc/{avc_pcm,avc_pcm_encode_wide,avc_run_pack_wide}.sv "$board"/prores_av1_stream_tb.cpp
inputs=()
for packet in "$output"/picture-*.prores; do
    inputs+=("$packet" "${packet%.prores}.obu")
done
"$output/obj/Vavant_prores_stream" "$output/capture.obu" "${inputs[@]}"
cmp "$fixture/expected.obu" "$output/capture.obu"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$board" python3 - "$fixture/expected.obu" "$output/capture.obu" "$((${#inputs[@]} / 2))" <<'PY'
import sys
from natural import frame_hashes
from stream_replay import AV1_DECODERS

reference = frame_hashes(AV1_DECODERS[0], sys.argv[1])
if len(reference) != int(sys.argv[3]):
    raise SystemExit("AV1 oracle decoded an unexpected picture count")
for decoder in AV1_DECODERS:
    if frame_hashes(decoder, sys.argv[2]) != reference:
        raise SystemExit(f"{decoder} decoded a different picture")
print(f"Verified {len(reference)} frames with {', '.join(AV1_DECODERS)}")
PY
