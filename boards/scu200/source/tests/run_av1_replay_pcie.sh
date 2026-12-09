#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(realpath -e -- "${1:?Supply the prepared AV1 replay fixture directory}")
read_window=${SCU200_AV1_REPLAY_READ_WINDOW:-1}
frames=${SCU200_AV1_REPLAY_SIM_FRAMES:-2}
[[ $frames =~ ^([2-9]|1[0-6])$ ]] || { echo "AV1 replay simulation supports 2 to 16 pictures" >&2; exit 2; }
case $read_window in
    1) write_beats=4 ;;
    4) write_beats=16 ;;
    *) echo "AV1 replay supports one or four requester credits" >&2; exit 2 ;;
esac
mkdir -p "$root/work"
out=${SCU200_AV1_REPLAY_SIM_OUT:-$(mktemp -d "$root/work/av1-pcie-sim.XXXXXX")}
mkdir -p "$out"
cd "$out"
export PYTHONDONTWRITEBYTECODE=1

python3 - "$fixture" "$frames" <<'PY'
import csv
import json
from pathlib import Path
import sys

fixture = Path(sys.argv[1])
count = int(sys.argv[2])
rows = json.loads((fixture / "replay.json").read_text())[:count]
if len(rows) != count:
    raise ValueError("PCIe replay fixture has too few pictures")
with Path("frames.csv").open("w", newline="") as stats, Path("reference.obu").open("wb") as output:
    writer = csv.writer(stats)
    writer.writerow(("index", "input_bytes", "output_bytes", "input_cycle", "keyframe", "reserved0", "reserved1"))
    for frame, row in enumerate(rows):
        name = f"input-{frame}.bin"
        link = Path(name)
        if not link.exists():
            link.symlink_to(fixture / name)
        if not link.samefile(fixture / name):
            raise ValueError(f"{link} points to a different fixture")
        packet = (fixture / f"expected-{frame}.obu").read_bytes()
        if link.stat().st_size != row["input_bytes"] or len(packet) != row["av1_bytes"]:
            raise ValueError("Replay fixture sizes do not match the manifest")
        output.write(packet)
        writer.writerow((frame, row["input_bytes"], row["av1_bytes"], 0, int(row["keyframe"]), 0, 0))
PY

vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
xvlog --sv "$vivado_root"/data/ip/xpm/{xpm_cdc/hdl/xpm_cdc.sv,xpm_memory/hdl/xpm_memory.sv,xpm_fifo/hdl/xpm_fifo.sv} \
    "$root"/rtl/common/*.sv "$root"/tests/{pcie_queued_prores_cdc_tb,queued_shared_ddr_model}.sv \
    > compile.log 2>&1
xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
xelab pcie_queued_prores_cdc_tb glbl -L unisims_ver -mt off -generic_top AV1_REPLAY=1 \
    -generic_top READ_BURST_BEATS=32 -generic_top "INPUT_WRITE_BURST_BEATS=$write_beats" \
    -generic_top "AV1_REPLAY_FRAMES=$frames" \
    -generic_top "READ_WINDOW=$read_window" \
    -generic_top INPUT_READ_BURST_BEATS=16 -s av1_replay_pins > elaborate.log 2>&1
sim_args=(-runall -testplusarg ref=. -testplusarg host_rc_extra_cycles=176
    -testplusarg packet_reread_width=16 -testplusarg packet_read_extra=20)
timeout --kill-after=10s 300s xsim av1_replay_pins "${sim_args[@]}" -log xsim.log
grep -q "^QUEUED_CDC_PASS frames=$frames .* pcie_fences=$frames$" xsim.log
if [[ $read_window == 4 ]]; then
    grep -Fxq 'PRORES_PCIE_READ_WINDOW credits=4 peak_queued=4' xsim.log
fi
cmp reference.obu native-pins.obu
if [[ ${SCU200_AV1_REPLAY_CANCEL_PENDING:-0} == 1 ]]; then
    timeout --kill-after=10s 300s xsim av1_replay_pins "${sim_args[@]}" \
        -testplusarg abort_pending_result -log abort.log
    grep -Fxq 'SCU200_EGRESS_PENDING_CANCEL_PASS fences=0 published=0' abort.log
fi
