#!/usr/bin/env bash
# Build on an isolated copy of the switchable profile simulation.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${2:?provide a fresh output directory}")
bash "$here/../stage.sh" "${1:?provide Drone 2 tune directory}" "$out"
cd "$out"
sha256sum --quiet -c "$here/source.sha256"
patch --batch -p1 --fuzz=0 < "$here/split.patch"
python3 -B - <<'PY'
from pathlib import Path
import json
cfg=json.loads(Path('drone.json').read_text())
cfg['profile_select']='independent_av1_av2'
for path in ['probe/config.json','drone.json']:
    Path(path).write_text(json.dumps(cfg,indent=2)+'\n')
PY
