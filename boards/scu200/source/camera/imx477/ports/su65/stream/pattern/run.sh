#!/usr/bin/env bash
# Run against a staged camera + stream tree. Never load a board or sensor.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
stage=$(realpath -e "${1:?supply the staged SU65 stream directory}")
frames=${2:-2}
[[ $frames =~ ^[1-9][0-9]*$ && $frames -ge 2 ]] || { echo "Need at least two frames" >&2; exit 2; }
case ${3:-} in
    "") phase=0 ;;
    --overflow|--reset) phase=1 ;;
    *) echo "Usage: $0 STAGE [frames] [--overflow|--reset]" >&2; exit 2 ;;
esac
command -v verilator >/dev/null || { echo "Verilator is required on PATH" >&2; exit 2; }
out=$(mktemp -d "$stage/pattern.XXXXXXXX")
echo "Pattern simulation $out"
cd "$out"
cp -r "$stage/rtl" .
mkdir camera
cp -r "$stage/camera/rtl" camera/
cp "$here"/{ip_models.sv,pattern.cpp} .
verilator --cc --exe --build -j 4 -Wno-fatal --top-module pattern_top \
    -DSCU200_COMPACT_DEMOSAIC rtl/*.sv camera/rtl/*.{sv,v} ip_models.sv pattern.cpp \
    >compile.log 2>&1 || { tail -50 compile.log; exit 1; }
obj_dir/Vpattern_top "$frames" "${3:-nominal}" | tee cycles.log
python3 -B "$here/verify.py" "$frames" --phase "$phase" | tee verify.log
