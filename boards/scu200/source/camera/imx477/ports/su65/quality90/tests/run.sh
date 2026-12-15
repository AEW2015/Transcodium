#!/usr/bin/env bash
# Run on an existing quality90 candidate. Never patch that tree.
set -euo pipefail
if [[ $# != 1 ]]; then
    echo "Usage: $0 STAGED_ROOT" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
project=$(cd -- "$here/../../../.." && pwd)
stage=$(realpath -e "$1")
rtl="$stage/rtl/common"
grep -q '^quality90 ' "$stage/su65.txt" || { echo "Expected a quality90 stage" >&2; exit 2; }
assets=${SCU200_AV1_FIXED_ASSETS:-"$project/../../work/av1-full-picture/xsim"}
root=${SCU200_IVERILOG_ROOT:-}
if [[ -n "$root" && -x $root/bin/iverilog ]]; then
    lib="$root/lib/x86_64-linux-gnu/ivl"
    compile=("$root/bin/iverilog" -B "$lib")
    simulate=("$root/bin/vvp" -M "$lib")
else
    compile=(iverilog)
    simulate=(vvp)
fi
work=$(mktemp -d "${TMPDIR:-/tmp}/su65-queue-abort.XXXXXXXX")
echo "Running $stage in $work"
cp "$assets"/{generated_dct.sv,fixed-cdfs.hex} "$work/"
cd "$work"
# Icarus 12 needs untyped CDF filename parameters and a concrete declared
# width in the header generator's $bits(output_port) generate condition.
grep -Fq 'output logic [143:0] frame_header,' "$rtl/av1_hd_headers.sv"
for module in av1_fixed_picture_encoder av1_fixed_tile av1_residual_tile av1_hd_headers; do
    sed -e 's/parameter string CDF_FILE/parameter CDF_FILE/g' \
        -e 's/\$bits(frame_header)/144/g' "$rtl/$module.sv" > "$module.sv"
done
# Inside a nested generate, Icarus needs an explicit localparam for
# the slice base. Drive the constant lanes procedurally like their peers.
sed -e 's/for (genvar j=0; j<16; j++) begin : vectors/for (genvar vn=0; vn<16; vn++) begin : vectors localparam integer j=vn;/' \
    -e 's/else assign i_data\[j\] = 0;/else initial i_data[j] = 0;/' \
    "$rtl/av1_block_recon_ddr.sv" > worker.sv
defs=()
if grep -Fq 'logic [4:0] gop_index;' av1_fixed_picture_encoder.sv; then
    defs=(-DVERIFY_PERIODIC)
fi
"${compile[@]}" -g2012 "${defs[@]}" -s abort_tb -o abort_tb ./*.sv \
    "$rtl"/{av1_picture_store,av1_tile_coeff_queue,av1_recon_plane}.sv \
    "$rtl"/{av1_frame_packet,av1_dct_coeff_tokens,av1_adaptive_tile,av1_cdf_bank}.sv \
    "$rtl"/{av1_cdf_update,tile_bytes,entropy_step}.sv "$here/abort_tb.sv"
timeout 180s "${simulate[@]}" abort_tb | tee result.log
grep -q '^SU65_QUEUE_ABORT_PASS$' result.log
if (( ${#defs[@]} )); then
    grep -q '^SU65_PERIODIC_PASS frames=61 failures=6$' result.log
fi
