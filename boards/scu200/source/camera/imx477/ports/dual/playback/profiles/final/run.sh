#!/usr/bin/env bash
# Run both roles concurrently against the same input. Other examples keep
# their original common-profile simulator and stay independent of this build.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=$(realpath "${1:?Drone 2 simulator directory}")
build=$(realpath "${2:?compiled final simulator}")
control=$(realpath "${3:?Drone 2 compare30/candidate folder}")
inputs=$(realpath "${4:?prepared inputs}")
cd "$here/../.."
export SCU200_AV1_FIXED_ASSETS="${SCU200_AV1_FIXED_ASSETS:-$PWD/../../../build/dual-assets}"
unset CAM8_MODES
read -r av1 av2 count scene < <(python3 -B - "$here/assignment.json" <<'PY'
import json,sys
spec=json.load(open(sys.argv[1]))
m={'Pilot':'P', 'Event':'E'}
print(m[spec['AV01']['profile']],m[spec['AV02']['profile']],spec['frames'],spec['source'])
PY
)
CAM8_AV1_MODES="$av1" CAM8_AV2_MODES="$av2" python3 -B drone2_bench.py "$base" "$build" "$build/example" \
    --frames "$count" --jobs 1 --inputs "$inputs" --reuse-baseline "$control" --windows "$scene"
