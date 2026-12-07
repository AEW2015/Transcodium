#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture0=$(realpath -e -- "${1:?Specify a prepared UHD ProRes fixture for stream 0}")
fixture1=$(realpath -e -- "${2:?Specify a prepared UHD ProRes fixture for stream 1}")
repeats="${SCU200_DUAL_REPEATS:-3}"
[[ $repeats =~ ^[1-9][0-9]*$ ]]
out="${SCU200_DUAL_OUT:-}"
if [[ -z $out ]]; then
    mkdir -p "$root/work"
    out=$(mktemp -d "$root/work/prores-stripe-dual.XXXXXX")
fi
mkdir -p "$out"
cd "$out"
printf 'Dual ProRes streaming test in %s\n' "$PWD"
export PYTHONDONTWRITEBYTECODE=1

for stream in 0 1; do
    fixture="fixture$stream"
    mkdir -p "$stream"
    PYTHONPATH="$root/tests" python3 - "${!fixture}" "$stream" "$repeats" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

from check_hd import SIZE

fixture = Path(sys.argv[1])
output = Path(sys.argv[2])
repeats = int(sys.argv[3])
manifest = json.loads((fixture / "manifest.json").read_text())
source = fixture / "input.bin"
if not source.is_file():
    source = fixture / "input.icpf"
payload = source.read_bytes()
if manifest["input_codec"] != "prores" or hashlib.sha256(payload).hexdigest() != manifest["input_sha256"]:
    raise ValueError("Unexpected ProRes input fixture")
units = manifest["access_units"]
scaled = (fixture / "scaled.nv12").read_bytes()
if len(scaled) != SIZE * len(units) or len(units) * repeats < 3:
    raise ValueError("Need a scaled reference and at least three replay pictures per stream")
packets = []
for index, unit in enumerate(units):
    start, size = unit["offset"], unit["size"]
    if start < 0 or size < 1 or start + size > len(payload):
        raise ValueError(f"Invalid ProRes packet extent at picture {index}")
    packet = output / f"packet-{index:03}.icpf"
    packet.write_bytes(payload[start:start + size])
    packets.append(f"{packet}\n")
(output / "playlist.txt").write_text("".join(packets) * repeats)
with (output / "scaled.nv12").open("wb") as reference:
    for _ in range(repeats):
        reference.write(scaled)
PY
done

verilator --cc --exe --build -j 2 -Wno-fatal --assert --top-module prores_transcode_stripe_dual \
    --Mdir obj_dual "$root"/rtl/prores/*.sv \
    "$root"/rtl/common/{packet_bytes,color_hd_spatial,tile_size_counter,entropy_step,tile_bytes}.sv \
    "$root/tests/prores_transcode_stripe_dual.cpp" > build.log 2>&1
timeout 180s ./obj_dual/Vprores_transcode_stripe_dual \
    0/stream.obu 0/playlist.txt 1/stream.obu 1/playlist.txt | tee sim.log

for stream in 0 1; do
    frames=$(wc -l < "$stream/playlist.txt")
    grep "^PRORES_DUAL_STREAM_PASS port=$stream frames=$frames " sim.log
    python3 "$root/tests/check_hd.py" "$stream/scaled.nv12" "$stream/stream.obu" "$frames" \
        --spatial --spatial-exact --report "$stream/verification.json"
done
