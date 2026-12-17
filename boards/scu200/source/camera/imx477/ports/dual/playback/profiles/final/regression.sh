#!/usr/bin/env bash
# Independent short controls for profile wiring and prediction history.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=$(realpath "${1:?Drone 2 simulator directory}")
build=$(realpath "${2:?compiled final simulator}")
control=$(realpath "${3:?Drone 2 compare6/candidate folder}")
inputs=$(realpath "${4:?prepared inputs}")
cd "$here/../.."
export SCU200_AV1_FIXED_ASSETS="${SCU200_AV1_FIXED_ASSETS:-$PWD/../../../build/dual-assets}"
unset CAM8_MODES
run_case() {
    local a=$1 b=$2 scene=$3
    CAM8_AV1_MODES="$a" CAM8_AV2_MODES="$b" python3 -B drone2_bench.py "$base" "$build" \
        "$build/check-$a-$b" --frames 6 --jobs 1 --inputs "$inputs" --reuse-baseline "$control" --windows "$scene"
}
run_case P E coast-slow &
reverse=$!
run_case PEPEPE P coast-slow &
first=$!
run_case E PEPEPE coast-slow &
second=$!
result=0
for pid in "$reverse" "$first" "$second"; do wait "$pid" || result=1; done
exit "$result"
