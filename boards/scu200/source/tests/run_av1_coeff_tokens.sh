#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
oracle=$(realpath -e -- "${1:?Supply the oracle directory from run_prores_quality_blocks.sh}")
vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
out=${SCU200_AV1_COEFF_OUT:-$(mktemp -d)}
mkdir -p "$out"
cd "$out"
cp "$oracle/coefficient-cdfs.hex" .
printf 'AV1 coefficient simulation in %s\n' "$PWD"
xvlog --sv "$vivado_root/data/ip/xpm/xpm_memory/hdl/xpm_memory.sv" \
    "$root"/rtl/common/{av1_dct_coeff_tokens,av1_residual_tile,av1_adaptive_tile,av1_cdf_bank,av1_cdf_update,tile_bytes,entropy_step}.sv \
    "$root/tests/av1_dct_coeff_tokens_tb.sv" > compile.log 2>&1
xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
xelab av1_dct_coeff_tokens_tb glbl -L unisims_ver -mt off -s av1_dct_coeff_tokens_tb > elaborate.log 2>&1
timeout --kill-after=5s 90s xsim av1_dct_coeff_tokens_tb -runall -testplusarg "ref=$oracle" -log xsim.log
grep -Fxq AV1_COEFF_TOKENS_PASS xsim.log
