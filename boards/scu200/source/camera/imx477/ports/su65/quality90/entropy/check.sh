#!/usr/bin/env bash
# Compare the original cam5 syntax with the quality90 single-engine profile.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
project=$(cd -- "$here/../../../.." && pwd)
assets=${SCU200_AV1_FIXED_ASSETS:-"$project/../../work/av1-full-picture/xsim"}
work=$(mktemp -d "${TMPDIR:-/tmp}/su65-quality-entropy.XXXXXXXX")
echo "Tile traces in $work"
if [[ $# -gt 0 ]]; then
    original=$(realpath -e "$1")
else
    original="$work/candidate"
    python3 -B "$project/ports/prepare.py" "$original" --store bram192 --tiles 1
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
python3 -B "$here/synthetic.py" "$work/dense.txt"
for variant in base quality; do
    dir="$work/$variant"
    mkdir -p "$dir/rtl/common"
    cp "$assets/fixed-cdfs.hex" "$dir"
    for module in av1_fixed_tile av1_dct_coeff_tokens av1_residual_tile av1_adaptive_tile \
                  tile_bytes entropy_step av1_cdf_bank av1_cdf_update; do
        cp "$original/rtl/common/$module.sv" "$dir/rtl/common"
    done
    defs=()
    if [[ $variant == quality ]]; then
        defs=(-DVERIFY_COMMAND_FIFO)
        for overlay in "$here/../../entropy" "$here/../../fastentropy" "$here"; do
            python3 -B "$overlay/apply.py" "$dir"
        done
    fi
    (
        cd "$dir"
        # Icarus 12 accepts an untyped string parameter for the seed filename.
        sed -i 's/parameter string CDF_FILE/parameter CDF_FILE/' rtl/common/av1_{fixed,residual}_tile.sv
        "${compile[@]}" -g2012 -s check -o check rtl/common/*.sv "$here/../../entropy/check.sv"
        timeout 90s "${simulate[@]}" check | tee check.log
        grep -q '^TEST_PASS bytes=5887 symbols=46433$' check.log
        "${compile[@]}" -g2012 "${defs[@]}" -s sample -o sample rtl/common/*.sv "$here/sample.sv"
        timeout 90s "${simulate[@]}" sample "+levels=$work/dense.txt" +blocks=64 +require_full | tee dense.log
        grep -q '^SAMPLE_PASS' dense.log
        mv sample.trace dense.trace
    )
done
for trace in "$work/base/"*trace; do
    name=$(basename "$trace")
    cmp "$trace" "$work/quality/$name"
    sha256sum "$work/quality/$name"
done
python3 -B - "$work/quality" <<'PY'
from pathlib import Path
import re
import sys
for log in Path(sys.argv[1]).glob("*.log"):
    if log.name == "check.log":
        continue
    cycles = re.findall(r"cycles_per_block=(\d+[.]\d+)", log.read_text())
    if len(cycles) != 3 or any(float(n)>500 for n in cycles):
        raise ValueError(f"Entropy throughput check failed for {log.name} at {cycles}")
PY
echo SU65_QUALITY90_ENTROPY_PASS
