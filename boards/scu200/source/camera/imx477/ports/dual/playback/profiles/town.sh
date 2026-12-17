#!/usr/bin/env bash
# Two controls and a repeating five-frame switch, decoded as continuous streams.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=$(realpath "${1:?Drone 2 simulator}")
control=$(realpath "${2:?Drone 2 30-frame control directory}")
build=$(realpath "${3:?profile simulator}")
inputs=$(realpath "${4:?prepared input directory}")
cd "$here/.."
export SCU200_AV1_FIXED_ASSETS="${SCU200_AV1_FIXED_ASSETS:-$PWD/../../../build/dual-assets}"
for mode in P E PPPPPEEEEEPPPPPEEEEEPPPPPEEEEE; do
    CAM8_MODES="$mode" nice -n 6 python3 -B drone2_bench.py "$base" "$build" "$build/town-$mode" \
        --frames 30 --jobs 1 --inputs "$inputs" --reuse-baseline "$control" --windows town \
        > "$build/town-$mode.log" 2>&1 &
    workers+=("$!")
done
result=0
for pid in "${workers[@]}"; do wait "$pid" || result=1; done
exit "$result"
