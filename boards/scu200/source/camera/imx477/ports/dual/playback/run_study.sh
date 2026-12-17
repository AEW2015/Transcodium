#!/usr/bin/env bash
# Run after compiling the simulators described in README.md. One worker by default.
set -euo pipefail
base=$(realpath "${1:?study build directory}")
here=$(cd "$(dirname "$0")" && pwd)
export OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
export CAM8_SCRATCH=${CAM8_SCRATCH:-/tmp}
python3 "$here/fetch.py" "$base/source"
run_scene() {
    local k=$1 input folder n path
    local runs=(checked/fresh checked/spill256 variants/q80 variants/q104 variants/q128
                variants/q128 adapt/q128 adapt/q104)
    local outputs=(probe/fresh probe/spill256 drone6/q80 drone6/q104 drone6/q128
                   drone30/q128 adapt30/q128 adapt30/q104)
    input="$base/benchmark/inputs/$k"
    if [[ ! -f "$base/benchmark/$k/results.json" ]]; then
        bash "$here/run_clip.sh" "$k" "$base/source" "$base/benchmark" "$base/checked/fresh/sim"
    fi
    if [[ ! -f "$base/control30/$k/results.json" ]]; then
        python3 "$here/prefix.py" "$base/benchmark" "$base/control30" "$k"
    fi
    for i in "${!runs[@]}"; do
        folder="$base/${outputs[i]}/$k"
        [[ ! -f "$folder/results.json" ]] || continue
        path="$base/${runs[i]}/sim"
        n=6
        if ((i>=5)); then n=30; fi
        CAM8_RAM="$input/playback.yuyv" python3 "$here/verify.py" "$path" \
            "$input/reference.i420" "$folder" --frames "$n" --scene "$k"
    done
}
for k in rockies-fast rockies-slow coast-fast coast-slow town; do run_scene "$k"; done
dest="$base/review"
mkdir -p "$dest"
if [[ ! -f "$dest/drone.mp4" ]]; then
    python3 "$here/preview.py" "$base/benchmark" "$dest/drone.mp4"
fi
if [[ ! -f "$dest/optimized.mp4" ]]; then
    python3 "$here/preview.py" "$base/adapt30/q128" "$dest/optimized.mp4"
fi
if [[ ! -f "$dest/quality.mp4" ]]; then
    python3 "$here/preview.py" "$base/adapt30/q104" "$dest/quality.mp4"
fi
python3 "$here/report.py" "$base/benchmark" "$dest" --movie "$dest/drone.mp4"
python3 "$here/probe.py" "$base/benchmark" "$base/probe" "$dest/spill.csv"
python3 "$here/drone_report.py" "$base" "$dest" --movie "$dest/optimized.mp4" --quality-movie "$dest/quality.mp4"
cp "$here/README.md" "$here/clips.json" "$dest/"
