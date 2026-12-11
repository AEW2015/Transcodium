#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
if [[ -n ${VIVADO_ROOT:-} ]]; then export PATH="$VIVADO_ROOT/bin:$PATH"; fi
if [[ $# -gt 1 ]]; then
    echo 'Usage: run_hevc_viewport.sh [new-output-directory]' >&2
    exit 2
fi
if [[ $# == 1 ]]; then
    mkdir -- "$1"
    out=$(realpath -- "$1")
else
    mkdir -p -- "$root/work"
    out=$(mktemp -d "$root/work/hevc-viewport.XXXXXX")
fi
printf 'HEVC viewport results %s\n' "$out"
cd "$out"

python3 -B "$root/tests/hevc_viewport_fixture.py"
timeout --kill-after=5s 60s xvlog --sv "$root/rtl/hevc_encode/"{hevc_cabac_writer,hevc_main_viewport_writer,hevc_main_viewport,hevc_main_viewport_capture}.sv \
    "$root/tests/hevc_viewport_capture_tb.sv" > compile.log 2>&1
timeout --kill-after=5s 60s xelab hevc_viewport_capture_tb -mt off -s hevc_viewport_capture > elaborate.log 2>&1
timeout --kill-after=5s 60s xsim hevc_viewport_capture -runall -log xsim.log
[[ $(grep -c '^HEVC_VIEWPORT_MEASURE frame=[0-2] cycles=[0-9]* bins=[0-9]* bin_stalls=[0-9]* bytes=[0-9]*$' xsim.log) == 3 ]]
grep -Eq '^HEVC_VIEWPORT_CAPTURE_XSIM_PASS frames=3 rejected=2 held_clocks=[1-9][0-9]*$' xsim.log

cmp expected.265 viewport.265
ffmpeg -nostdin -v error -xerror -err_detect explode -threads 1 -c:v hevc -f hevc \
    -i viewport.265 -map 0:v:0 -fps_mode passthrough -pix_fmt yuv420p -f rawvideo - \
    | cmp expected.i420 -
printf 'HEVC_VIEWPORT_STOCK_PASS frames=3 bytes=%s samples=36864\n' "$(wc -c < viewport.265)"
