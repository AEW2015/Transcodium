#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
oracle=$(realpath -e -- "${1:?Supply the oracle directory from run_prores_quality_blocks.sh}")
reference=$(realpath -e -- "${2:?Supply the independent three-picture I420 reference}")
libaom_source=$(realpath -e -- "${SCU200_LIBAOM_SOURCE:?Supply the pinned libaom source}")
mkdir -p "$root/work"
out=${SCU200_AV1_RECON_DDR_OUT:-$(mktemp -d "$root/work/av1-block-recon-ddr.XXXXXX")}
mkdir -p "$out"
cd "$out"
cp "$oracle"/{quant.txt,expected-levels-[0-2].txt,expected-recon-[0-2].bin} .
python3 "$root/vivado/generate_av1_dct.py" "$libaom_source" generated_dct.sv
xvlog --sv generated_dct.sv "$root"/rtl/common/{av1_block_rows,av1_recon_plane,av1_block_recon_ddr}.sv \
    "$root/tests/av1_block_recon_ddr_tb.sv" > compile.log 2>&1
for plane in 0 1 2; do
    for packed in 0 1; do
        case_id="$plane-$packed"
        xelab av1_block_recon_ddr_tb -mt off -generic_top "PLANE=$plane" -generic_top "PACKED_ROWS=$packed" \
            -s "recon_${plane}_$packed" > "elaborate-$case_id.log" 2>&1
        timeout --kill-after=10s 30s xsim "recon_${plane}_$packed" -log "plane-$case_id.log" \
            -runall -testplusarg "input=$reference"
        grep -Fxq "AV1_BLOCK_RECON_DDR_PASS plane=$plane blocks=3" "plane-$case_id.log"
    done
done
