#!/usr/bin/env bash
# Full post-ISP encoder simulation with synthetic YUYV and a stock AV1 decoder.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d "$(realpath "${TMPDIR:-/tmp}")/su45-stream.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
python3 -B "$here/../stage.py" "$work/design"
cd "$work/design"
cp "$here"/{drive.cpp,ingress_anchor.sv} .
build=()
if command -v make >/dev/null; then
    build=(--build -j "${JOBS:-2}")
fi
verilator --cc --exe "${build[@]}" -Wno-fatal --top-module ingress_anchor \
    rtl/*.sv camera/rtl/imx477_av1_source.sv camera/rtl/imx477_stream_ingress.sv \
    ingress_anchor.sv drive.cpp > compile.log 2>&1 || { tail -50 compile.log >&2; exit 1; }
if [[ ${#build[@]} -eq 0 ]]; then
    # An unpacked Verilator toolchain may have C++ but no GNU Make.
    inc="${VERILATOR_ROOT:?Set VERILATOR_ROOT or install make}/include"
    "${CXX:-g++}" -std=c++17 -O1 -pthread -I"$inc" -I"$inc/vltstd" -Iobj_dir \
        drive.cpp obj_dir/*.cpp "$inc"/{verilated,verilated_threads}.cpp -latomic -o obj_dir/Vingress_anchor
fi
obj_dir/Vingress_anchor
python3 -B host/pack.py --keys 0 stream.ivf frame-{0,1,2}.tile
ffmpeg -nostdin -v error -xerror -c:v libdav1d -i stream.ivf -pix_fmt yuv420p -f rawvideo decoded.i420
python3 -B - <<'PY'
from pathlib import Path

neutral = bytes([128]) * (1920 * 1088 * 3 // 2)
bright = bytearray(neutral)
for y in range(256, 384):
    bright[1920*y + 256:1920*y + 384] = bytes([160]) * 128
if Path("decoded.i420").read_bytes() != neutral + bright + neutral:
    raise SystemExit("Expected three exact decoded frames with a square in frame 1")
print("SU45_STREAM_PASS frames=3 keys=1 changed_blocks=0,64,0")
PY
