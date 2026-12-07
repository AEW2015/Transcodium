#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 3 ]]; then
    printf 'Usage: %s prores|prores_fast|prores_direct|prores_parallel FIXTURE OUTPUT\n' "$0" >&2
    exit 2
fi
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
rtl="$board/../scu200/source/rtl"
fixture=$(realpath -e -- "$2")
output=$(realpath -m -- "$3")
flags=("-GPRORES_CODEC=1'b1")
defines=-DPRORES_TEST
case "$1" in
    prores) raster=decoded.nv12 ;;
    prores_fast|prores_direct|prores_parallel)
        flags+=("-GPRORES_EARLY_SCALE=1'b1")
        defines+=" -DPRORES_EARLY_SCALE_TEST"
        raster=scaled.nv12
        if [[ "$1" != prores_fast ]]; then
            flags+=("-GPRORES_DIRECT_SUM=1'b1")
            defines+=" -DPRORES_DIRECT_SUM_TEST"
            if [[ "$1" == prores_parallel ]]; then
                flags+=("-GPRORES_PARALLEL_PASSES=1'b1")
            fi
        fi
        ;;
    *) printf 'Unknown ProRes profile %s\n' "$1" >&2; exit 2 ;;
esac
test -s "$fixture/$raster"
mkdir -- "$output"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$board" python3 - "$fixture" "$output" <<'PY'
from pathlib import Path
import sys
from natural import packets

fixture, output = map(Path, sys.argv[1:])
for index, (source, expected) in enumerate(packets(fixture, "prores")):
    (output / f"picture-{index:06d}.prores").write_bytes(source)
    (output / f"picture-{index:06d}.obu").write_bytes(expected)
PY

verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-3}" \
    --top-module gop_axi_tb "${flags[@]}" -CFLAGS "$defines" --Mdir "$output/obj" \
    "$board"/{gop_axi_tb,avant_codec_protocol,avant_natural_codec}.sv "$rtl"/prores/*.sv \
    "$rtl"/common/{color_hd_spatial,entropy_step,nv12_down2,pitched_picture_io,pitched_word_ddr,picture_banks,scale_encode_hd,tile_bytes,tile_size_counter}.sv \
    "$board"/natural_tb.cpp
inputs=()
for packet in "$output"/picture-*.prores; do
    inputs+=("$packet" "${packet%.prores}.obu")
done
"$output/obj/Vgop_axi_tb" "$fixture/$raster" "$output/capture.obu" "${inputs[@]}"
cmp "$fixture/expected.obu" "$output/capture.obu"
