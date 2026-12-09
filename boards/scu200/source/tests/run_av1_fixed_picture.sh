#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(realpath -e -- "${1:?Supply the prepared ProRes fixture directory}")
reference=$(realpath -e -- "$fixture/reference.i420")
libaom_source=$(realpath -e -- "${SCU200_LIBAOM_SOURCE:?Supply the pinned libaom source directory}")
libaom_build=$(realpath -e -- "${SCU200_LIBAOM_BUILD:?Supply the matching libaom build directory}")
prores=${SCU200_AV1_FIXED_PRORES:-1}
height=${SCU200_AV1_FIXED_HEIGHT:-64}
parallel_tiles=${SCU200_AV1_FIXED_PARALLEL_TILES:-0}
tile_address_width=${SCU200_AV1_TILE_ADDRESS_WIDTH:-16}
entropy_fast_path=${SCU200_AV1_ENTROPY_FAST_PATH:-0}
entropy_commit_retire=${SCU200_AV1_ENTROPY_COMMIT_RETIRE:-0}
reuse_sign_records=${SCU200_AV1_SIGN_RECORD_REUSE:-0}
[[ $prores == 0 || $prores == 1 ]]
[[ $parallel_tiles == 0 || $parallel_tiles == 1 ]]
[[ $height == 64 || $height == 1088 || ( $height == 128 && $prores == 0 ) ]]
[[ $tile_address_width == 16 || ( $tile_address_width == 17 && $height == 1088 ) ]]
[[ $entropy_fast_path == 0 || $entropy_fast_path == 1 ]]
[[ $entropy_commit_retire == 0 || $entropy_commit_retire == 1 ]]
[[ $reuse_sign_records == 0 || $reuse_sign_records == 1 ]]
width=128
watchdog=900
if [[ $height == 1088 ]]; then
    width=1920
    watchdog=3600
fi
if [[ -z ${SCU200_AV1_FIXED_OUT:-} ]]; then
    mkdir -p "$root/work"
    SCU200_AV1_FIXED_OUT=$(mktemp -d "$root/work/av1-fixed-picture.XXXXXX")
fi
mkdir -p "$SCU200_AV1_FIXED_OUT"
cd "$SCU200_AV1_FIXED_OUT"
echo "AV1 fixed-picture output directory $(pwd)"

include_probe=()
if [[ -n ${SCU200_LIBAOM_PROBE_INCLUDE:-} ]]; then
    include_probe+=(-I "$SCU200_LIBAOM_PROBE_INCLUDE")
fi
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -I "$libaom_source" -I "$libaom_build" "${include_probe[@]}" \
    "$root/tests/prores_reference_oracle.c" "$libaom_build/libaom.a" -lm -pthread -o reference_oracle
./reference_oracle 96 --fixed-tile . "$reference" "$height" | tee oracle.log
if [[ $prores == 1 ]]; then
    for frame in 0 1 2; do
        ln -sf "$fixture/packet-$frame.icpf" "packet-$frame.icpf"
        stat -Lc '%s' "packet-$frame.icpf"
    done > sizes.txt
    ln -sf "$fixture/reject.icpf" reject.icpf
    stat -Lc '%s' reject.icpf >> sizes.txt
fi

python3 "$root/vivado/generate_av1_dct.py" "$libaom_source" generated_dct.sv
vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
xvlog --sv "$vivado_root/data/ip/xpm/xpm_memory/hdl/xpm_memory.sv" > compile.log 2>&1
xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
xvlog --sv generated_dct.sv "$root"/rtl/common/{av1_fixed_picture_encoder,av1_fixed_tile,av1_tile_coeff_queue,av1_inter_plane_schedule,av1_hd_headers,av1_frame_packet,av1_picture_store,av1_intra_edges,av1_block_rows,av1_block_recon_ddr,av1_recon_plane,av1_residual_tile,av1_dct_coeff_tokens,av1_adaptive_tile,av1_cdf_bank,av1_cdf_update,entropy_step,tile_bytes,pitched_word_ddr,packet_bytes}.sv \
    "$root"/rtl/prores/*.sv "$root"/tests/{queued_shared_ddr_model,av1_fixed_picture_tb}.sv >> compile.log 2>&1
xelab av1_fixed_picture_tb glbl -L unisims_ver -mt off -generic_top "PRORES_INGRESS=$prores" -generic_top "HEIGHT=$height" \
    -generic_top "PARALLEL_TILES=$parallel_tiles" -generic_top "FULL_TILE_ADDRESS_WIDTH=$tile_address_width" \
    -generic_top "NO_FLUSH_FAST_PATH=$entropy_fast_path" -generic_top "RETIRE_NO_FLUSH_AT_COMMIT=$entropy_commit_retire" \
    -generic_top "REUSE_BASE_SIGN_RECORD=$reuse_sign_records" \
    -s av1_fixed_picture > elaborate.log 2>&1
timeout --kill-after=10s "${watchdog}s" xsim av1_fixed_picture -runall -log xsim.log
grep -Eq "^AV1_FIXED_PICTURE_PASS frames=3 bytes=[1-9][0-9]* prores=$prores$" xsim.log

python3 - "$width" "$height" <<'PYCODE'
import struct
import sys
from pathlib import Path

with Path("rtl.ivf").open("wb") as output:
    output.write(struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32, b"AV01",
                             int(sys.argv[1]), int(sys.argv[2]), 30, 1, 3, 0))
    for frame in range(3):
        payload = Path(f"rtl-{frame}.obu").read_bytes()
        tiles = [Path(f"tile-{frame}-{tile}.bin").read_bytes() for tile in range(2)]
        tile_bytes = (len(tiles[0]) - 1).to_bytes(3, "little") + b"".join(tiles)
        if not payload.endswith(tile_bytes):
            end = len(payload)
            for offset, (got, expected) in enumerate(zip(payload[-len(tile_bytes):], tile_bytes)):
                if got != expected:
                    raise SystemExit(f"Frame {frame} tile byte {offset}: got {got:02x}, expected {expected:02x}")
            raise SystemExit(f"Frame {frame} has an incomplete tile payload ({end} bytes)")
        output.write(struct.pack("<IQ", len(payload), frame))
        output.write(payload)
PYCODE

for decoder in libdav1d libaom-av1; do
    ffmpeg -y -nostdin -v error -xerror -threads 1 -c:v "$decoder" -f ivf -i rtl.ivf \
        -map 0:v -pix_fmt yuv420p -f rawvideo "$decoder.i420"
    cmp tile-recon.i420 "$decoder.i420"
done
ffmpeg -y -nostdin -v error -f ivf -i rtl.ivf -map 0:v -c:v copy rtl.mp4
echo "AV1_FIXED_PICTURE_STOCK_DECODE_PASS frames=3 decoders=libdav1d,libaom-av1 prores=$prores"
