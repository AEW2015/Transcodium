#!/usr/bin/env bash
# Copy a known Drone 2 simulation stage. Never edit the routed source tree.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=$(realpath "${1:?provide directory containing Drone 2 probe}")
out=$(realpath -m "${2:?provide a fresh output directory}")
test ! -e "$out/probe" && test ! -e "$out/bench" && test ! -e "$out/rtl" || exit 2
mkdir -p "$out/bench"
cp -R "$base/probe" "$here/../rtl" "$out/"
cp "$here/../sim/bench.sv" "$here/../sim/drive.cpp" "$out/bench/"
cd "$out"
sha256sum --quiet -c "$here/source.sha256"
patch --batch -p1 --fuzz=0 < "$here/modes.patch"
cp "$here/profile_select.sv" rtl/
cp "$here/compile.sh" .
python3 -B - <<'PY'
from pathlib import Path
import json
cfg=json.loads(Path('probe/config.json').read_text())
if (cfg['av1_anchor_kib'],cfg['av2_spill_kib'],cfg['av2_key_qindex'],cfg['adaptive'])!=(112,32,128,True):
    raise ValueError("Need the Drone 2 adaptive Q128 paired build")
cfg.update(av2_spill_kib=96, profile_select='PE', av2_expanded_event_cutoff=2)
for name in ('probe/config.json','drone.json'):
    Path(name).write_text(json.dumps(cfg,indent=2)+'\n')
PY
