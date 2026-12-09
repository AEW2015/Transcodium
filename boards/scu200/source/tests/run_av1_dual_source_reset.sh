#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(realpath -e -- "${1:?Supply the prepared ProRes fixture directory}")
assets=$(realpath -e -- "${2:?Supply the 1088-line fixed-picture simulation output directory}")
out=${SCU200_AV1_DUAL_RESET_OUT:-}
if [[ -z $out ]]; then
    mkdir -p "$root/work"
    out=$(mktemp -d "$root/work/av1-dual-source-reset.XXXXXX")
fi
mkdir -p "$out"
cd "$out"
[[ -s "$assets/generated_dct.sv" && -s "$assets/fixed-cdfs.hex" && -s "$assets/rtl-0.obu" ]]
[[ -s "$fixture/packet-0.icpf" && -s "$fixture/packet-1.icpf" ]]
cp -- "$assets/fixed-cdfs.hex" .
ln -sfn -- "$assets/rtl-0.obu" keyframe.obu
ln -sfn -- "$fixture/packet-0.icpf" packet-0.icpf
ln -sfn -- "$fixture/packet-1.icpf" packet-1.icpf
stat -Lc '%s' packet-0.icpf packet-1.icpf keyframe.obu > sizes.txt

vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
xvlog --sv "$vivado_root/data/ip/xpm/xpm_memory/hdl/xpm_memory.sv" > compile.log 2>&1
xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
xvlog --sv "$assets/generated_dct.sv" "$root"/rtl/common/{av1_fixed_picture_encoder,av1_fixed_tile,av1_tile_coeff_queue,av1_inter_plane_schedule,av1_hd_headers,av1_frame_packet,av1_picture_store,av1_intra_edges,av1_block_rows,av1_block_recon_ddr,av1_recon_plane,av1_residual_tile,av1_dct_coeff_tokens,av1_adaptive_tile,av1_cdf_bank,av1_cdf_update,av1_windowed_word_ddr,av1_window_store,av1_dual_source_capture,av1_frame_write_arbiter,entropy_step,tile_bytes,pitched_word_ddr,packet_bytes}.sv \
    "$root"/rtl/prores/*.sv "$root"/tests/{queued_shared_ddr_model,av1_dual_source_reset_tb}.sv >> compile.log 2>&1
xelab av1_dual_source_reset_tb glbl -L unisims_ver -mt off -s av1_dual_source_reset > elaborate.log 2>&1
timeout --kill-after=10s "${SCU200_AV1_DUAL_RESET_WATCHDOG:-1800}s" xsim av1_dual_source_reset -runall -log xsim.log
grep -q '^AV1_DUAL_SOURCE_RESET_PASS held_cycles=64 fresh_key_bytes=' xsim.log
cmp recovered.obu keyframe.obu
