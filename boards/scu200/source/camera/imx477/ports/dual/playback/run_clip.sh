#!/usr/bin/env bash
set -euo pipefail
key=${1:?clip label}
src=$(realpath "${2:?media directory}")
root=$(realpath -m "${3:?output root}")
out="$root/$key"
sim=$(realpath "${4:?simulation executable}")
cd "$(dirname "$0")"
export OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
read -r fn start frames hash < <(python3 - "$key" <<'PY'
import json,sys
m=json.load(open("clips.json"))
r=m["tests"][sys.argv[1]]
s=m[r["clip"]]
print(s["filename"],r["start"],r["frames"],s["sha256"])
PY
)
python3 prepare.py "$src/$fn" "$root/inputs/$key" --start "$start" --frames "$frames" --sha256 "$hash"
CAM8_RAM="$root/inputs/$key/playback.yuyv" python3 verify.py "$sim" "$root/inputs/$key/reference.i420" "$out" --scene "$key" --frames "$frames"
