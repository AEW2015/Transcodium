#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
project=$(cd -- "$here/../../.." && pwd)
assets=${SCU200_AV1_FIXED_ASSETS:-"$project/../../work/av1-full-picture/xsim"}
work=$(mktemp -d "${TMPDIR:-/tmp}/su65-entropy.XXXXXXXX")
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

for variant in base compact; do
    dir="$work/$variant"
    mkdir -p "$dir/rtl/common"
    cp "$assets/fixed-cdfs.hex" "$dir"
    for module in av1_fixed_tile av1_dct_coeff_tokens av1_residual_tile av1_adaptive_tile \
                  tile_bytes entropy_step av1_cdf_bank av1_cdf_update; do
        cp "$original/rtl/common/$module.sv" "$dir/rtl/common"
    done
    if [[ $variant == compact ]]; then
        python3 -B "$here/apply.py" "$dir"
    fi
    (
        cd "$dir"
        # Icarus 12 accepts an untyped string parameter for the hex filename.
        sed -i 's/parameter string CDF_FILE/parameter CDF_FILE/' rtl/common/av1_{fixed,residual}_tile.sv
        "${compile[@]}" -g2012 -s check -o test rtl/common/*.sv "$here/check.sv"
        timeout 60s "${simulate[@]}" test | tee results
        grep -q '^TEST_PASS bytes=5887 symbols=46433$' results
    )
done
cmp "$work/base/trace" "$work/compact/trace"
sha256sum "$work/"{base,compact}/trace
echo SU65_ENTROPY_PASS
