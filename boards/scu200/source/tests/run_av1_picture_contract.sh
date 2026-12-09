#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p "$root/work"
out=${SCU200_AV1_PICTURE_OUT:-$(mktemp -d "$root/work/av1-picture.XXXXXX")}
mkdir -p "$out"
cd "$out"

xvlog -sv "$root"/rtl/common/{av1_picture_store,pitched_word_ddr,av1_hd_headers,av1_frame_packet,av1_intra_mode_select,av1_block_rows,av1_intra_edges,av1_tile_coeff_queue,av1_dual_source_capture,av1_inter_plane_schedule}.sv \
    "$root"/tests/{queued_shared_ddr_model,av1_picture_store_tb,av1_hd_headers_tb,av1_intra_mode_select_tb,av1_block_rows_tb,av1_intra_edges_tb,av1_tile_coeff_queue_tb,av1_prefenced_source_tb,av1_dual_source_capture_tb,av1_inter_plane_schedule_tb}.sv > compile.log 2>&1
for slots in 2 8; do
    xelab av1_tile_coeff_queue_tb -mt off -generic_top "SLOTS=$slots" -s "tile_coeff_queue_$slots" \
        > "queue-$slots-elaborate.log" 2>&1
    timeout --kill-after=10s 30s xsim "tile_coeff_queue_$slots" -log "queue-$slots.log" -runall
    grep -Eq "^AV1_TILE_COEFF_QUEUE_PASS .* slots=$slots$" "queue-$slots.log"
done
xelab av1_picture_store_tb -mt off -s picture_store > store-elaborate.log 2>&1
timeout --kill-after=10s 150s xsim picture_store -log store.log -runall
grep -q '^AV1_PICTURE_STORE_PASS commits=3 rejected=2 ' store.log
xelab av1_picture_store_tb -mt off -generic_top FULL_SIZE=1 -s picture_geometry > geometry-elaborate.log 2>&1
timeout --kill-after=10s 150s xsim picture_geometry -log geometry.log -runall
grep -Fxq 'AV1_HD_GEOMETRY_PASS blocks=8160' geometry.log
xelab av1_picture_store_tb -mt off -generic_top FULL_SIZE=1 -generic_top PARALLEL_TILES=1 \
    -s parallel_picture_geometry > parallel-geometry-elaborate.log 2>&1
timeout --kill-after=10s 150s xsim parallel_picture_geometry -log parallel-geometry.log -runall
grep -Fxq 'AV1_PARALLEL_GEOMETRY_PASS blocks=8160' parallel-geometry.log
xelab av1_prefenced_source_tb -mt off -s prefenced_source > prefenced-elaborate.log 2>&1
timeout --kill-after=10s 30s xsim prefenced_source -log prefenced.log -runall
grep -q '^AV1_PREFENCED_SOURCE_PASS ' prefenced.log
xelab av1_dual_source_capture_tb -mt off -s dual_source_capture > capture-elaborate.log 2>&1
timeout --kill-after=10s 120s xsim dual_source_capture -log capture.log -runall
grep -q '^AV1_DUAL_SOURCE_CAPTURE_PASS ' capture.log
xelab av1_inter_plane_schedule_tb -mt off -s inter_plane_schedule > inter-plane-elaborate.log 2>&1
timeout --kill-after=10s 30s xsim inter_plane_schedule -log inter-plane.log -runall
grep -q '^AV1_INTER_PLANE_SCHEDULE_PASS ' inter-plane.log
xelab av1_hd_headers_tb -mt off -s hd_headers > header-elaborate.log 2>&1
timeout --kill-after=10s 30s xsim hd_headers -log headers.log -runall
grep -Fxq AV1_HD_HEADER_PACK_PASS headers.log
xelab av1_intra_mode_select_tb -mt off -s intra_modes > intra-elaborate.log 2>&1
timeout --kill-after=10s 30s xsim intra_modes -log intra.log -runall
grep -Fxq 'AV1_INTRA_MODE_PASS blocks=6' intra.log
for size in 4 8 16; do
    xelab av1_block_rows_tb -mt off -generic_top "N=$size" -s "block_rows_$size" > "rows-$size-elaborate.log" 2>&1
    timeout --kill-after=10s 30s xsim "block_rows_$size" -log "rows-$size.log" -runall
    grep -Fxq "AV1_BLOCK_ROWS_PASS size=$size valid=3 rejected=2" "rows-$size.log"
    xelab av1_block_rows_tb -mt off -generic_top "N=$size" -generic_top PACKED_ROWS=1 \
        -s "packed_rows_$size" > "packed-rows-$size-elaborate.log" 2>&1
    timeout --kill-after=10s 30s xsim "packed_rows_$size" -log "packed-rows-$size.log" -runall
    grep -Fxq "AV1_BLOCK_PACKED_ROWS_PASS size=$size read_requests_per_visible_row=1" "packed-rows-$size.log"
done
for size in 8 16; do
    xelab av1_intra_edges_tb -mt off -generic_top "N=$size" -s "intra_edges_$size" > "edges-$size-elaborate.log" 2>&1
    timeout --kill-after=10s 30s xsim "intra_edges_$size" -log "edges-$size.log" -runall
    grep -Fxq "AV1_INTRA_EDGES_PASS size=$size blocks=8160" "edges-$size.log"
done

python3 - <<'PY'
import struct
from pathlib import Path

with Path("headers.ivf").open("wb") as output:
    output.write(struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32, b"AV01",
                             1920, 1080, 30, 1, 3, 0))
    for index in range(3):
        payload = Path(f"header-{index}.obu").read_bytes()
        output.write(struct.pack("<IQ", len(payload), index))
        output.write(payload)
PY

ffmpeg -nostdin -v trace -f ivf -i headers.ivf -map 0:v -c:v copy \
    -bsf:v trace_headers -f null - > trace.log 2>&1
python3 - <<'PY'
from pathlib import Path
import re

trace = [line for line in Path("trace.log").read_text().splitlines()
         if line.startswith("[trace_headers @")]
fields = {
    "frame_type": [0, 1, 1],
    "base_q_idx": [96, 148, 160],
    "disable_cdf_update": [0, 0, 0],
    "disable_frame_end_update_cdf": [1, 1, 1],
    "width_in_sbs_minus_1[0]": [15, 15, 15],
    "width_in_sbs_minus_1[1]": [13, 13, 13],
    "height_in_sbs_minus_1[0]": [16, 16, 16],
    "tile_size_bytes_minus1": [2, 2, 2],
    "refresh_frame_flags": [1, 1],
    **{f"ref_frame_idx[{index}]": [0, 0] for index in range(7)},
}
for field, expected in fields.items():
    pattern = re.compile(rf"\s{re.escape(field)}\s+[01]+\s+=\s+(\d+)$")
    actual = [int(match[1]) for line in trace if (match := pattern.search(line))]
    if actual != expected:
        raise SystemExit(f"{field} expected {expected}, got {actual}")
geometry = "size 1920x1080  upscaled 1920  render 1920x1080  subsample 2x2  bitdepth 8  tiles 1x2."
if sum(geometry in line for line in trace) != 3:
    raise SystemExit("The AV1 parser did not report the expected geometry for all three headers")
print("AV1_HD_HEADER_PARSE_PASS frames=3")
PY
