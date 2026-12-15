#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
project=$(cd -- "$here/../../.." && pwd)
assets=${SCU200_AV1_FIXED_ASSETS:-"$project/../../work/av1-full-picture/xsim"}
work=$(mktemp -d "${TMPDIR:-/tmp}/su65-fastentropy.XXXXXXXX")
echo "Tile traces in $work"
if [[ $# -gt 0 ]]; then
    original=$(realpath -e "$1")
else
    original="$work/candidate"
    python3 -B "$project/ports/prepare.py" "$original" --mode paired-fast --store bram192 \
        --stage route --tiles 1 --dct shared --fabric split --read-window 1
fi
root=${SCU200_IVERILOG_ROOT:-}
if [[ -n "$root" && -x $root/bin/iverilog ]]; then
    lib="$root/lib/x86_64-linux-gnu/ivl"
    compile=("$root/bin/iverilog" -B "$lib")
    simulate=("$root/bin/vvp" -M "$lib")
else
    compile=(iverilog)
    simulate=(vvp)
fi

for variant in base compact fast ac; do
    dir="$work/$variant"
    mkdir -p "$dir/rtl/common"
    cp "$assets/fixed-cdfs.hex" "$dir"
    for module in av1_fixed_tile av1_dct_coeff_tokens av1_residual_tile av1_adaptive_tile \
                  tile_bytes entropy_step av1_cdf_bank av1_cdf_update; do
        cp "$original/rtl/common/$module.sv" "$dir/rtl/common"
    done
    if [[ $variant != base ]]; then
        python3 -B "$here/../entropy/apply.py" "$dir"
        if [[ $variant == fast || $variant == ac ]]; then python3 -B "$here/apply.py" "$dir"; fi
        if [[ $variant == ac ]]; then python3 -B "$here/ac.py" "$dir"; fi
    fi
    (
        cd "$dir"
        # Icarus 12 accepts an untyped string parameter for the hex filename.
        sed -i 's/parameter string CDF_FILE/parameter CDF_FILE/' rtl/common/av1_{fixed,residual}_tile.sv
        "${compile[@]}" -g2012 -s check -o test rtl/common/*.sv "$here/../entropy/check.sv"
        timeout 60s "${simulate[@]}" test | tee results
        grep -q '^TEST_PASS bytes=5887 symbols=46433$' results
        fast=0
        ac=0
        if [[ $variant == fast || $variant == ac ]]; then fast=1; fi
        if [[ $variant == ac ]]; then ac=1; fi
        "${compile[@]}" -g2012 -s cadence -Pcadence.FAST="$fast" -Pcadence.AC="$ac" -o cadence rtl/common/*.sv "$here/cadence.sv"
        timeout 60s "${simulate[@]}" cadence | tee cadence.log
        grep -q '^CADENCE_PASS symbols=49560 ' cadence.log
    )
done
cmp "$work/base/trace" "$work/compact/trace"
cmp "$work/base/trace" "$work/fast/trace"
cmp "$work/base/trace" "$work/ac/trace"
sha256sum "$work/"{base,compact,fast,ac}/trace
cmp "$work/base/cadence.trace" "$work/compact/cadence.trace"
cmp "$work/base/cadence.trace" "$work/fast/cadence.trace"
cmp "$work/base/cadence.trace" "$work/ac/cadence.trace"
sha256sum "$work/"{base,compact,fast,ac}/cadence.trace
python3 -B - "$work" <<'PYTEST'
from pathlib import Path
import re
import sys

def cycles(variant):
    text = (Path(sys.argv[1]) / variant / "cadence.log").read_text()
    return {(int(key), int(group)): int(n) for key, group, n in
            re.findall(r"key=(\d) group=(\d) blocks=64 cycles=(\d+)", text)}

compact, fast, ac = map(cycles, ("compact", "fast", "ac"))
for key in (0, 1):
    for group in (0, 1, 2, 3):
        if not ac[key, group] <= fast[key, group] < compact[key, group]:
            raise SystemExit(f"skip or DC timing regression, key={key} group={group}")
    if ac[key, 5] >= fast[key, 5]:
        raise SystemExit(f"low-frequency AC timing regression, key={key}")
PYTEST
echo SU65_FAST_ENTROPY_PASS
