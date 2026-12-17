#!/usr/bin/env bash
# Inputs are the Drone 2 simulation and matching six-frame controls.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=$(realpath "${1:?Drone 2 simulator}")
control=$(realpath "${2:?Drone 2 six-frame control results}")
build=$(realpath "${3:?profile simulator}")
inputs=$(realpath "${4:?prepared input directory}")
cd "$here/.."
export SCU200_AV1_FIXED_ASSETS="${SCU200_AV1_FIXED_ASSETS:-$PWD/../../../build/dual-assets}"
for mode in PEPEPE P E; do
    CAM8_MODES="$mode" python3 -B drone2_bench.py "$base" "$build" "$build/test-$mode" \
        --frames 6 --jobs "${JOBS:-4}" --inputs "$inputs" --reuse-baseline "$control" \
        --windows town rockies-fast rockies-slow coast-slow
done
python3 -B "$here/check.py" "$build"
