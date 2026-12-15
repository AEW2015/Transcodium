#!/usr/bin/env bash
# Compare byte-by-byte against the existing unbounded-precision range model.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
source_tree=$(cd -- "$here/../../../../../.." && pwd)
base=${SCU200_CAM5_SOURCE:-$source_tree}
tests=$(realpath -e "${SCU200_SOURCE_TESTS:-$source_tree/tests}")
root=${SCU200_IVERILOG_ROOT:-}
if [[ -n $root ]]; then
    root=$(realpath -e "$root")
    lib="$root/lib/x86_64-linux-gnu/ivl"
    compile=("$root/bin/iverilog" -B "$lib")
    simulate=("$root/bin/vvp" -M "$lib")
else
    compile=(iverilog)
    simulate=(vvp)
fi
entropy=$(realpath -e "${1:-$base/rtl/common/entropy_step.sv}")
work=$(mktemp -d "${TMPDIR:-/tmp}/su65-writer.XXXXXXXX")
cd "$work"
PYTHONPATH="$tests" python3 -B - <<'PY'
from pathlib import Path
from random import Random
from model import cdf, range_bytes

# The repeating sequence narrows the arithmetic interval around 1/2.
# Pick a final interval on either side to resolve a long run of FFs.
prefix = bytes([8, 0, 3, 15, 14, 0, 0, 15, 15]) * 128
random = Random(7101)
for name, data in {
    "empty": b"",
    "below": prefix + bytes([7]),
    "above": prefix + bytes([9]),
    "leading": bytes([15]) * 255,
    "random": bytes(random.randrange(16) for _ in range(50000)),
}.items():
    bounds = tuple(2048 * (15 - n) for n in range(16))
    tile = range_bytes(cdf(bounds, symbol) for symbol in data)
    Path(name + ".symbols").write_bytes(data)
    Path(name + ".tile").write_bytes(tile)
PY
"${compile[@]}" -g2012 -s writer_tb -o writer_tb "$entropy" "$here"/{tile_bytes,writer_tb}.sv
"${simulate[@]}" writer_tb
