#!/usr/bin/env bash
set -euo pipefail
s=$(realpath "${1:?provide the staged cam8 detail directory}")
here=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${2:-$here/../../../../build/ddr-playback}")
cd "$here"
mkdir -p "$out"
# Compare the set and digests of compiled encoder sources against the
# routed detail profile. Exclude PCIe, host and sensor-only files.
expected=../../detail/scu200/source.sha256
diff -u <(grep -E '  \./(rtl/.*[.]sv|camera/rtl/imx477_av1_source[.]sv|platform/stream_pair[.]sv)$' "$expected") \
    <(cd "$s" && printf '%s\n' ./rtl/*.sv ./camera/rtl/imx477_av1_source.sv ./platform/stream_pair.sv |
        LC_ALL=C sort | xargs sha256sum)
if [[ -f "$out/sim" || -e "$out/probe" ]]; then
    echo "Supply a new build directory" >&2
    exit 2
fi
if [[ ${CAM8_DRONE2:-0} != 0 ]]; then
    if [[ ${CAM8_DRONE2} != 1 || ${CAM8_DRONE:-} != 128 || ${CAM8_DRONE_ADAPTIVE:-0} != 1 || ${CAM8_AV1_CUTOFF:-96} != 96 ]]; then
        echo "Drone 2 requires CAM8_DRONE2=1 CAM8_DRONE=128 CAM8_DRONE_ADAPTIVE=1 CAM8_AV1_CUTOFF=96" >&2
        exit 2
    fi
fi
if [[ -n ${CAM8_DRONE:-} ]]; then
    [[ ${CAM8_PROBE_SPILL:-0} == 0 ]]
    mkdir "$out/probe"
    cp -R "$s/rtl" "$s/platform" "$s/camera" "$out/probe/"
    if [[ ${CAM8_DRONE_ADAPTIVE:-0} == 1 ]]; then
        grep -E '  \./rtl/av2_(ac_symbols|adaptive|adaptive_tables|range|stream|syntax)[.]sv$' \
            ../../adaptive/scu200/source.sha256 | sed 's@\./rtl/@./adaptive/@' | (cd "$s" && sha256sum --quiet -c -)
        for module in ac_symbols adaptive adaptive_tables range stream syntax; do
            cp "$s/adaptive/av2_$module.sv" "$out/probe/rtl/"
        done
    fi
    s="$out/probe"
    python3 -B ../drone.py "$s/rtl" "$CAM8_DRONE" "${CAM8_AV1_CUTOFF:-96}"
elif [[ ${CAM8_PROBE_SPILL:-0} == 1 ]]; then
    # Isolate the AC escape limit on a private copy, after validating the inputs.
    # Never change the approved detail profile or synthesize this probe.
    mkdir "$out/probe"
    cp -R "$s/rtl" "$s/platform" "$s/camera" "$out/probe/"
    s="$out/probe"
    sed -i 's/spill \[0:32767\]/spill [0:262143]/; s/\[15:0\] pointer/[18:0] pointer/; s/pointer\[15\]/pointer[18]/; s/pointer\[14:0\]/pointer[17:0]/g' "$s/rtl/av2_ac_predict.sv"
    echo 'SIMULATION ONLY: 256 KiB spill probe'
fi
verilator --version
verilator --cc --exe --build -O3 -j 5 -Wno-fatal -DCAM8_SKIP_BLANKING \
    -CFLAGS '-O3 -march=native -DNDEBUG' -MAKEFLAGS 'OPT_FAST=-O3' \
    --Mdir "$out/obj_dir" --top-module bench "$s"/rtl/*.sv \
    "$s"/camera/rtl/imx477_av1_source.sv "$s"/platform/stream_pair.sv \
    "$PWD"/../rtl/*.sv "$PWD/bench.sv" "$PWD/drive.cpp" -o "$out/sim" >"$out/build.log" 2>&1 || {
    tail -30 "$out/build.log"; exit 1; }
if [[ -f "$out/probe/config.json" ]]; then
    cp "$out/probe/config.json" "$out/drone.json"
    (cd "$out" && sha256sum sim drone.json > drone.sha256)
fi
echo "SIM_OK $out/sim"
