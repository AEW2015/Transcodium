#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd -- "$here/../../.." && pwd)
out=${SCU200_UART_SIM_OUT:-$(mktemp -d /tmp/scu200-avc-uart-sim.XXXXXX)}
mkdir -p "$out"
cd "$out"
export PYTHONDONTWRITEBYTECODE=1
expected=$(python3 "$here/check_avc.py")
[[ $expected =~ bytes=([0-9]+)[[:space:]]crc32=([0-9a-f]{8})$ ]]
bytes=${BASH_REMATCH[1]}
crc=${BASH_REMATCH[2]}
verilator --binary --timing --assert -j 1 -Wno-fatal --top-module selftest_tb \
    "$root"/rtl/avc/{avc_pcm,avc_pcm_selftest}.sv "$here/selftest_tb.sv" > build.log 2>&1
timeout 60s ./obj_dir/Vselftest_tb "+expect_bytes=$bytes" "+expect_crc=$crc" | tee sim.log
grep -q "^SCU200_AVC_SELFTEST_PASS repeats=2 bytes=$bytes crc32=$crc$" sim.log
