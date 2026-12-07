#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if (( $# < 3 || $# % 2 != 1 )); then
    printf 'Usage: %s BUILD_DIR PACKET.PRORES REFERENCE.NV12 [PACKET.PRORES REFERENCE.NV12 ...]\n' "$0" >&2
    printf '   or: %s BUILD_DIR --fixture CAMERA_FIXTURE\n' "$0" >&2
    printf 'Set AVANT_PRORES_LANES=2 or 3. AVANT_PRORES_DIRECT_STREAM and AVANT_PRORES_BUFFER_PAYLOAD accept 0 or 1.\n' >&2
    exit 2
fi
lanes=${AVANT_PRORES_LANES:-2}
direct_stream=${AVANT_PRORES_DIRECT_STREAM:-1}
buffer_payload=${AVANT_PRORES_BUFFER_PAYLOAD:-0}
if [[ $lanes != 2 && $lanes != 3 || $direct_stream != 0 && $direct_stream != 1 ||
      $buffer_payload != 0 && $buffer_payload != 1 ]]; then
    printf 'Expected 2 or 3 entropy lanes and stream and buffer settings of 0 or 1.\n' >&2
    exit 2
fi
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
rtl="$board/../scu200/source/rtl"
output=$(realpath -m -- "$1")
shift
mkdir -- "$output"
if [[ $# == 2 && $1 == --fixture ]]; then
    mkdir -- "$output/frames" "$output/coefficients"
    export AVANT_COEFFICIENT_DIR="$output/coefficients"
    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$board" python3 - "$2" "$output/frames" <<'PY'
import json
from pathlib import Path
import sys

from quality import FRAME_BYTES, digest
from quality_camera_fixture import checked_planes

fixture, output = map(Path, sys.argv[1:])
manifest = json.loads((fixture / "manifest.json").read_text())
input_path = fixture / "input.prores"
if manifest["input_codec"] != "prores" or digest(input_path) != manifest["input_sha256"]:
    raise ValueError("ProRes fixture hash mismatch")
with input_path.open("rb") as packets, (fixture / "scaled.nv12").open("rb") as raster:
    for index, unit in enumerate(manifest["access_units"]):
        if unit["offset"] != packets.tell() or unit["size"] <= 0:
            raise ValueError("Invalid ProRes packet boundary")
        packet = packets.read(unit["size"])
        if len(packet) != unit["size"]:
            raise ValueError("Incomplete ProRes packet")
        frame = raster.read(FRAME_BYTES)
        checked_planes(frame, unit["scaled"])
        (output / f"packet-{index:04d}.prores").write_bytes(packet)
        (output / f"packet-{index:04d}.nv12").write_bytes(frame)
    if packets.read(1) or raster.read(1):
        raise ValueError("Unlisted data in fixture")
PY
    set --
    for packet in "$output"/frames/packet-*.prores; do
        set -- "$@" "$packet" "${packet%.prores}.nv12"
    done
fi
verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-3}" \
    --top-module avant_prores_luma_transform_tb -I"$board" --Mdir "$output/obj" \
    -GLANES="$lanes" -GDIRECT_STREAM="$direct_stream" -GBUFFER_PAYLOAD="$buffer_payload" \
    "$rtl"/prores/*.sv "$board/avant_av1_luma_transform.sv" "$board/avant_av1_luma_quant.sv" \
    "$board/avant_prores_luma_transform_tb.sv" "$board/avant_prores_luma_transform_tb.cpp" \
    > "$output/build.log" 2>&1
{
    printf 'prores_entropy_lanes=%s direct_stream=%s buffer_payload=%s\n' "$lanes" "$direct_stream" "$buffer_payload"
    "$output/obj/Vavant_prores_luma_transform_tb" "$@"
} | tee "$output/replay.log"
