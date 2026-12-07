#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd -- "$here/../../.." && pwd)
mkdir -p "$root/work"
out=$(mktemp -d "$root/work/avc-pcie-sim.XXXXXX")
printf 'Simulation directory %s\n' "$out"
cd "$out"
export PYTHONDONTWRITEBYTECODE=1
expected=$(python3 "$here/check_avc.py")
[[ $expected =~ bytes=([0-9]+)[[:space:]]crc32=([0-9a-f]{8})$ ]]
bytes=${BASH_REMATCH[1]}
crc=${BASH_REMATCH[2]}
timeout 30s xvlog -sv "$root"/rtl/avc/{avc_pcm,avc_pcm_selftest}.sv \
    "$root"/rtl/common/{queued_codec_bar,queued_codec_cq_cc}.sv "$here/avc_pcie_tb.sv"
timeout 60s xelab -mt off avc_pcie_tb -s avc_pcie_tb_snapshot
timeout 180s xsim avc_pcie_tb_snapshot -runall \
    -testplusarg "expect_bytes=$bytes" -testplusarg "expect_crc=$crc" | tee simulation.log
grep -q "^SCU200_AVC_PCIE_RTL_PASS resets=2 bytes=$bytes crc32=$crc$" simulation.log
