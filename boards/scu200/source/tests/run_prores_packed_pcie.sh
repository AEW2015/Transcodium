#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(realpath -e -- "${1:?Specify a prepared UHD ProRes fixture with at least two pictures}")
request_bytes="${SCU200_PACKED_PCIE_REQUEST_BYTES:-128}"
completion_bytes="${SCU200_PACKED_PCIE_COMPLETION_BYTES:-64}"
[[ $request_bytes == 128 || $request_bytes == 256 ]]
[[ $completion_bytes == 64 || $completion_bytes == 128 ]]
out="${SCU200_PACKED_PCIE_OUT:-}"
if [[ -z $out ]]; then
    mkdir -p "$root/work"
    out=$(mktemp -d "$root/work/prores-packed-pcie.XXXXXX")
fi
mkdir -p "$out"
cd "$out"
printf 'Queued packed ProRes test in %s\n' "$PWD"
export PYTHONDONTWRITEBYTECODE=1

# Reuse both physical descriptors once. Keep the codec reference history
# continuous across repeats, so a reset or old result cannot pass the check.
PYTHONPATH="$root/tests" python3 - "$fixture" <<'PY'
import csv
import hashlib
import json
from pathlib import Path
import sys

from check_hd import SIZE, continuous_reference
import spatial_hd_model
import spatial_model

fixture = Path(sys.argv[1])
manifest = json.loads((fixture / "manifest.json").read_text())
source = fixture / "input.bin"
if not source.is_file():
    source = fixture / "input.icpf"
payload = source.read_bytes()
if manifest["input_codec"] != "prores" or hashlib.sha256(payload).hexdigest() != manifest["input_sha256"]:
    raise ValueError("Unexpected ProRes input fixture")
units = manifest["access_units"][:2]
with (fixture / "scaled.nv12").open("rb") as file:
    pixels = file.read(2 * SIZE)
if len(units) != 2 or len(pixels) != 2 * SIZE:
    raise ValueError("Expected at least two prepared ProRes pictures")
means = [spatial_hd_model.means_of(pixels[start:start+SIZE]) for start in (0, SIZE)]
pictures, _, _ = continuous_reference(spatial_model, spatial_hd_model.flatten, means, 4)
Path("fixture").mkdir(exist_ok=True)
Path("scaled.nv12").write_bytes(pixels * 2)
with open("frames.csv", "w", newline="") as table, open("reference.obu", "wb") as reference:
    writer = csv.writer(table)
    writer.writerow(("index", "input_bytes", "output_bytes", "input_cycle", "keyframe", "unused0", "unused1"))
    for index, (packet, _, key) in enumerate(pictures):
        unit = units[index % len(units)]
        start, size = unit["offset"], unit["size"]
        Path(f"fixture/packet-{index:02}.icpf").write_bytes(payload[start:start+size])
        reference.write(packet)
        writer.writerow((index, size, len(packet), 0, int(key), 0, 0))
PY

vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
xvlog --sv "$vivado_root"/data/ip/xpm/{xpm_cdc/hdl/xpm_cdc.sv,xpm_memory/hdl/xpm_memory.sv,xpm_fifo/hdl/xpm_fifo.sv} \
    "$root"/rtl/{common,prores}/*.sv "$root"/tests/{pcie_queued_prores_cdc_tb,queued_shared_ddr_model}.sv \
    > compile.log 2>&1
xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
xelab pcie_queued_prores_cdc_tb glbl -L unisims_ver -mt off -generic_top DECODER_LANES=4 \
    -generic_top "MAX_RX_REQUEST=$request_bytes" -generic_top "COMPLETION_BYTES=$completion_bytes" \
    -generic_top READ_BURST_BEATS=32 -generic_top INPUT_WRITE_BURST_BEATS=4 \
    -generic_top INPUT_READ_BURST_BEATS=16 -s pin > elaborate.log 2>&1
timeout --kill-after=10s 30s xsim pin -runall -testplusarg ref=. -testplusarg cold_link -log cold-link.log
grep '^QUEUED_CDC_COLD_LINK_PASS ' cold-link.log
timeout --kill-after=10s 18m xsim pin -runall -testplusarg ref=. \
    -testplusarg host_rc_extra_cycles=176 -testplusarg packet_reread_width=16 \
    -testplusarg packet_read_extra=20 -log xsim.log
grep '^QUEUED_CDC_PASS frames=4 .* pcie_fences=4$' xsim.log
grep '^QUEUED_CDC_DDR .* frame_reads=0 frame_writes=0 ' xsim.log
cmp reference.obu native-pins.obu
python3 "$root/tests/check_hd.py" scaled.nv12 native-pins.obu 4 \
    --spatial --spatial-exact --report quality.json
