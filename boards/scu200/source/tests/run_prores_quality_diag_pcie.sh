#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(realpath -e -- "${1:?Supply the prepared ProRes quality fixture}")
mkdir -p "$root/work"
out=${SCU200_PRORES_DIAG_OUT:-$(mktemp -d "$root/work/prores-quality-diag.XXXXXX")}
mkdir -p "$out"
cd "$out"
export PYTHONDONTWRITEBYTECODE=1

sources=()
profile=QUALITY_DIAG=1
watchdog=950
geometry=()
parallel_tiles=${SCU200_AV1_PARALLEL_TILES:-0}
window_memory=${SCU200_AV1_WINDOW_MEMORY:-0}
packed_rows=${SCU200_AV1_PACKED_ROWS:-0}
dual_source=${SCU200_AV1_DUAL_SOURCE:-0}
inter_planes=${SCU200_AV1_OVERLAP_INTER_PLANES:-0}
entropy_fast_path=${SCU200_AV1_ENTROPY_FAST_PATH:-0}
entropy_commit_retire=${SCU200_AV1_ENTROPY_COMMIT_RETIRE:-0}
reuse_sign_records=${SCU200_AV1_SIGN_RECORD_REUSE:-0}
retime_prores_word=${SCU200_AV1_RETIME_PRORES_WORD:-0}
tile_address_width=${SCU200_AV1_TILE_ADDRESS_WIDTH:-16}
coeff_block_slots=${SCU200_AV1_COEFF_BLOCK_SLOTS:-2}
[[ $parallel_tiles == 0 || $parallel_tiles == 1 ]]
[[ $window_memory == 0 || $window_memory == 1 ]]
[[ $packed_rows == 0 || ( $packed_rows == 1 && $window_memory == 1 ) ]]
[[ $dual_source == 0 || ( $dual_source == 1 && $packed_rows == 1 ) ]]
[[ $inter_planes == 0 || ( $inter_planes == 1 && $parallel_tiles == 1 && $packed_rows == 1 ) ]]
[[ $entropy_fast_path == 0 || ( $entropy_fast_path == 1 && -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ) ]]
[[ $entropy_commit_retire == 0 || ( $entropy_commit_retire == 1 && -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ) ]]
[[ $reuse_sign_records == 0 || ( $reuse_sign_records == 1 && -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ) ]]
[[ $retime_prores_word == 0 || ( $retime_prores_word == 1 && -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ) ]]
[[ $tile_address_width == 16 || ( $tile_address_width == 17 && ${SCU200_AV1_FULL_PICTURE:-0} == 1 ) ]]
[[ $coeff_block_slots == 2 || ( $coeff_block_slots == 8 && $parallel_tiles == 1 ) ]]
if [[ $parallel_tiles == 1 || $window_memory == 1 ]]; then
    [[ -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ]]
fi
if [[ $window_memory == 1 ]]; then
    [[ ${SCU200_AV1_FULL_PICTURE:-0} == 1 ]]
fi
codec_khz=${SCU200_PRORES_PIN_CODEC_KHZ:-200000}
host_queue_depth=${SCU200_PRORES_PIN_HOST_QUEUE_DEPTH:-2}
[[ $codec_khz =~ ^[1-9][0-9]{0,6}$ && ( $host_queue_depth == 1 || $host_queue_depth == 2 ) ]]
[[ $dual_source == 0 || $host_queue_depth == 2 ]]
if [[ ${SCU200_AV1_FULL_PICTURE:-0} == 1 ]]; then
    [[ -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ]]
    geometry=(-generic_top FULL_PICTURE=1)
    watchdog=3600
fi
if [[ -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ]]; then
    fixed=$(realpath -e "$SCU200_AV1_FIXED_PCIE_ASSETS")
    cp "$fixed"/{fixed-cdfs.hex,generated_dct.sv} .
    sources=(generated_dct.sv)
    profile=FIXED_AV1=1
    PYTHONPATH="$root/host" python3 - "$fixture" "$fixed" <<'PYCODE'
import csv
from pathlib import Path
import sys
from replay_av1 import load_fixed_prores

packets, fixed = map(Path, sys.argv[1:])
units, _ = load_fixed_prores(fixed, packets)
with Path("frames.csv").open("w", newline="") as table, Path("reference.obu").open("wb") as stream:
    writer = csv.writer(table)
    writer.writerow(("index", "input_bytes", "output_bytes", "input_cycle", "keyframe", "reserved0", "reserved1"))
    for frame, unit in enumerate(units):
        link = Path(f"input-{frame}.bin")
        packet = packets / f"packet-{frame}.icpf"
        if not link.exists():
            link.symlink_to(packet)
        if not link.samefile(packet):
            raise ValueError(f"{link} points to a different input packet")
        stream.write(unit["expected"])
        writer.writerow((frame, unit["size"], len(unit["expected"]), 0, int(unit["keyframe"]), 0, 0))
PYCODE
else
    python3 "$root/host/prores_quality_diag.py" prepare "$fixture" .
fi
vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
xvlog --sv "$vivado_root"/data/ip/xpm/{xpm_cdc/hdl/xpm_cdc.sv,xpm_memory/hdl/xpm_memory.sv,xpm_fifo/hdl/xpm_fifo.sv} \
    "${sources[@]}" "$root"/rtl/{common,prores}/*.sv "$root"/tests/{pcie_queued_prores_cdc_tb,queued_shared_ddr_model}.sv \
    > compile.log 2>&1
xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
xelab pcie_queued_prores_cdc_tb glbl -L unisims_ver -mt off -generic_top "$profile" \
    -generic_top "CODEC_CLOCK_KHZ=$codec_khz" -generic_top "HOST_QUEUE_DEPTH=$host_queue_depth" \
    -generic_top "PARALLEL_TILES=$parallel_tiles" -generic_top "WINDOW_MEMORY=$window_memory" \
    -generic_top "PACKED_ROWS=$packed_rows" -generic_top "DUAL_SOURCE=$dual_source" \
    -generic_top "FULL_TILE_ADDRESS_WIDTH=$tile_address_width" -generic_top "OVERLAP_INTER_PLANES=$inter_planes" \
    -generic_top "COEFF_BLOCK_SLOTS=$coeff_block_slots" \
    -generic_top "NO_FLUSH_FAST_PATH=$entropy_fast_path" -generic_top "RETIRE_NO_FLUSH_AT_COMMIT=$entropy_commit_retire" \
    -generic_top "REUSE_BASE_SIGN_RECORD=$reuse_sign_records" -generic_top "RETIME_WORD_DECODER=$retime_prores_word" \
    -generic_top READ_BURST_BEATS=32 -generic_top INPUT_WRITE_BURST_BEATS=16 \
    -generic_top READ_WINDOW=4 -generic_top INPUT_READ_BURST_BEATS=16 "${geometry[@]}" -s prores_quality_pins \
    > elaborate.log 2>&1
timeout --kill-after=10s "${watchdog}s" xsim prores_quality_pins -runall -testplusarg ref=. \
    -testplusarg host_rc_extra_cycles=176 -testplusarg packet_reread_width=16 \
    -testplusarg packet_read_extra=20 -log xsim.log
grep -Fxq 'PRORES_PCIE_READ_WINDOW credits=4 peak_queued=4' xsim.log
if [[ -n ${SCU200_AV1_FIXED_PCIE_ASSETS:-} ]]; then
    grep -Eq '^QUEUED_CDC_PASS frames=3 bytes=[1-9][0-9]* .* pcie_fences=3$' xsim.log
    cmp reference.obu native-pins.obu
    xvlog --sv "$root/tests/codec_stream_tail_tb.sv" >> compile.log 2>&1
    xelab codec_stream_tail_tb -mt off -s codec_stream_tail > tail-elaborate.log 2>&1
    timeout --kill-after=5s 30s xsim codec_stream_tail -runall -log tail.log
    grep -Fxq 'CODEC_STREAM_TAIL_PASS lengths=8 malformed=1' tail.log
    xvlog --sv "$root/tests/codec_clock_bridge_tb.sv" >> compile.log 2>&1
    xelab codec_clock_bridge_tb glbl -L unisims_ver -mt off -s codec_clock_bridge > bridge-elaborate.log 2>&1
    timeout --kill-after=5s 30s xsim codec_clock_bridge -runall -log bridge.log
    grep -q '^CODEC_CLOCK_BRIDGE_PIPELINE_PASS flushed=' bridge.log
    xvlog --sv "$root/tests/queued_codec_bar_pipeline_tb.sv" >> compile.log 2>&1
    xelab queued_codec_bar_pipeline_tb -mt off -s bar_pipeline > bar-elaborate.log 2>&1
    timeout --kill-after=5s 30s xsim bar_pipeline -runall -log bar.log
    grep -Fxq QUEUED_CODEC_BAR_PIPELINE_PASS bar.log
    echo AV1_FIXED_PICTURE_PCIE_PASS
else
    grep -q '^QUEUED_CDC_PASS frames=4 bytes=192 .* pcie_fences=4$' xsim.log
    python3 "$root/host/prores_quality_diag.py" verify expected.dat native-pins.dat
fi
