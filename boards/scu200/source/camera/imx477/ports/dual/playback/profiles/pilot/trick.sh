#!/usr/bin/env bash
# Compare the first eight frames starting at the peak Pilot second, after a fresh reset.
set -euo pipefail
here=$(dirname "$(realpath "$0")")
cd "$here/../.."
solo=$(realpath "$1"); paired=$(realpath "$2"); root=$(realpath "$3"); out=$(realpath -m "$4")
name=freestyle-peak
export CAM8_AV1_MODES=E CAM8_AV2_MODES=P
python3 -B - "$root/source" "$solo/inputs/$name" <<'PY'
from pathlib import Path
import sys,json
from prepare import prepare
s=json.loads(Path('clips.json').read_text())['freestyle']
prepare(Path(sys.argv[1])/s['filename'], Path(sys.argv[2]),748,8,s['sha256'])
PY
mkdir -p "$solo/control"
export CAM8_RAM="$solo/inputs/$name/playback.yuyv"
python3 -B verify.py "$paired/sim" "$solo/inputs/$name/reference.i420" "$solo/control/$name" --frames 8 --scene "$name" > "$solo/control/$name.log" 2>&1 || { tail -10 "$solo/control/$name.log"; exit 1; }
printf '%s\n' uv136 uv152 trim detail pilot small_dc half neutral | xargs -P 2 -n1 bash -ec '
    python3 -B "$0/run.py" "$1" "$1/inputs" "$1/control" "$2" "$3" "$4" 8 > "$2/$3-$4.log" 2>&1 || { tail -10 "$2/$3-$4.log"; exit 255; }
    tail -1 "$2/$3-$4.log"
' "$here" "$solo" "$out" "$name"
