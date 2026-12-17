#!/usr/bin/env bash
# From imx477, after hw/vivado/stage.py as in DRONE2.md:
# bash "$P/hw/tests/anchor.sh" "$B" "$O/anchor"
# Requires Verilator 5 with --timing. Results are in "$O/anchor/anchor.log".
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
stage=$(realpath "${1:?provide the Drone 2 hardware stage}")
out=$(realpath -m "${2:?provide a test build directory}")
mkdir -p "$out"
(cd "$stage" && sha256sum --quiet -c source.sha256)
rtl="$stage/rtl/drone"
verilator --binary --timing -j 2 --top-module anchor_test --Mdir "$out/obj" \
    "$rtl/anchor_store.sv" "$rtl/anchor_blocks.sv" "$here/anchor_test.sv" \
    > "$out/build.log" 2>&1 || { tail -30 "$out/build.log"; exit 1; }
"$out/obj/Vanchor_test" | tee "$out/anchor.log"
grep -qx 'AV1_ANCHOR_PASS' "$out/anchor.log"
