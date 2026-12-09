#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(realpath -e -- "${1:?Supply three packet-N.icpf files and a malformed reject.icpf}")
mkdir -p "$root/work"
out=${SCU200_PRORES_QUALITY_OUT:-$(mktemp -d "$root/work/prores-quality.XXXXXX")}
mkdir -p "$out"
cd "$out"
xvlog --sv "$root"/rtl/common/packet_bytes.sv "$root"/rtl/prores/*.sv \
    "$root/tests/prores_quality_frontend_tb.sv" > compile.log 2>&1
elab_options=()
if [[ -n ${SCU200_LIBAOM_SOURCE:-} ]]; then
    python3 "$root/vivado/generate_av1_dct.py" "$SCU200_LIBAOM_SOURCE" generated_dct.sv
    vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
    xvlog --sv "$vivado_root/data/ip/xpm/xpm_memory/hdl/xpm_memory.sv" >> compile.log 2>&1
    xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
    xvlog --sv generated_dct.sv "$root"/rtl/common/{av1_recon_plane,av1_last_block_recon}.sv \
        "$root"/rtl/common/{av1_dct_coeff_tokens,av1_residual_tile,av1_adaptive_tile,av1_cdf_bank,av1_cdf_update,tile_bytes,entropy_step}.sv \
        "$root/tests/prores_reference_block_check.sv" >> compile.log 2>&1
    oracle_vectors=${SCU200_PRORES_QUALITY_ORACLE:-$fixture}
    cp "$oracle_vectors"/{quant.txt,coefficient-cdfs.hex,expected-joined-residual-[0-2].bin} .
    elab_options=(glbl -L unisims_ver -generic_top RECONSTRUCT_BLOCKS=1)
fi
xelab prores_quality_frontend_tb "${elab_options[@]}" -mt off -s prores_quality_frontend_tb > elaborate.log 2>&1
timeout --kill-after=10s 600s xsim prores_quality_frontend_tb -runall -testplusarg "ref=$fixture" -log xsim.log
grep -Fxq 'PRORES_QUALITY_FRONTEND_PASS frames=3' xsim.log
