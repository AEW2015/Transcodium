#!/usr/bin/env bash
# Functional test with the same Q80 oracle as the camera pattern simulation.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
stage=$(realpath -e "${1:?supply the staged SU65 stream directory}")
input=${2:?supply a padded 1920x1088 I420 input file}
frames=${3:-2}
[[ $frames =~ ^[1-9][0-9]*$ && $frames -ge 2 ]] || { echo "Need at least two frames" >&2; exit 2; }
command -v verilator >/dev/null || { echo "Verilator is required on PATH" >&2; exit 2; }
out=$(mktemp -d "$stage/replay.XXXXXXXX")
echo "Encoder simulation $out"
head -c "$((3133440 * frames))" "$input" > "$out/rtl.i420"
[[ $(stat -c %s "$out/rtl.i420") == "$((3133440 * frames))" ]]
cd "$out"
cp -r "$stage/rtl" .
cp "$here/replay.cpp" .
verilator --cc --exe --build -j 4 -Wno-fatal --top-module su65_av1_stream \
    rtl/*.sv replay.cpp >compile.log 2>&1 || { tail -50 compile.log; exit 1; }
obj_dir/Vsu65_av1_stream | tee cycles.log
python3 -B "$here/pattern/verify.py" --replay "$frames"
