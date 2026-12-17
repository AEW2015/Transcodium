#!/usr/bin/env bash
set -euo pipefail
base=$(realpath "${1:?supply a study directory containing detail/}")
here=$(cd "$(dirname "$0")" && pwd)
unset CAM8_DRONE2 CAM8_PROBE_SPILL CAM8_DRONE CAM8_DRONE_ADAPTIVE CAM8_AV1_CUTOFF
bash "$here/build.sh" "$base/detail" "$base/checked/fresh"
CAM8_PROBE_SPILL=1 bash "$here/build.sh" "$base/detail" "$base/checked/spill256"
for q in 80 104 128; do
    CAM8_DRONE="$q" bash "$here/build.sh" "$base/detail" "$base/variants/q$q"
done
for q in 104 128; do
    CAM8_DRONE_ADAPTIVE=1 CAM8_DRONE="$q" bash "$here/build.sh" "$base/detail" "$base/adapt/q$q"
done
