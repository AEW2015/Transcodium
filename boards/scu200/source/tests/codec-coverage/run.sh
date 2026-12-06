#!/usr/bin/env bash
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=$(cd -- "$here/../.." && pwd)
mode=${1:-all}
case "$mode" in
    all|hevc-synthetic) [[ $# -le 1 ]] ;;
    hevc-to-avc) [[ $# == 2 ]]; source=$(realpath -e -- "$2") ;;
    *) printf 'Usage: %s [all|hevc-synthetic|hevc-to-avc INPUT.hevc]\n' "$0" >&2; exit 2 ;;
esac
if [[ -z ${SCU200_COVERAGE_OUT:-} ]]; then
    mkdir -p "$root/work"
    SCU200_COVERAGE_OUT=$(mktemp -d "$root/work/codec-coverage.XXXXXX")
fi
mkdir -p "$SCU200_COVERAGE_OUT"
cd "$SCU200_COVERAGE_OUT"

build_avc() {
    local direction=$1 flags=()
    if [[ $direction == decode ]]; then flags=(-CFLAGS -DAVC_DECODE); fi
    verilator --cc --exe --build -j 2 -Wno-fatal --assert \
        --top-module "avc_pcm_$direction" --Mdir "obj_avc_$direction" "${flags[@]}" \
        "$root/rtl/avc/avc_pcm.sv" "$here/avc_tb.cpp" > "build-avc-$direction.log" 2>&1
}

decode_to_avc() {
    local codec=$1 source=$2 top flags=() output="decode-$1"
    mkdir "$output"
    (
        cd "$output"
        python3 "$root/tests/prepare_capture.py" "$codec" "$source" fixture
        PYTHONPATH="$root/tests" python3 - "$codec" "$source" <<'PYTHON'
import json
from pathlib import Path
import subprocess
import sys

from fixtures import FFMPEG, START
from prepare_capture import LUMA, prores_nv12

mode, source = sys.argv[1:]
fixture = Path("fixture")
payload = (fixture / "input.bin").read_bytes()
if mode == "hevc":
    # The original closed-GOP fixture delimits its access units with AUD NALs.
    offsets = [m.start() for m in START.finditer(payload) if (payload[m.end()] >> 1) & 63 == 35]
    if len(offsets) != 2 or offsets[0] != 0:
        raise ValueError("Expected two Annex B HEVC access units delimited by AUD")
    packets = [payload[:offsets[1]], payload[offsets[1]:]]
else:
    units = json.loads((fixture / "manifest.json").read_text())["access_units"]
    if len(units) != 2:
        raise ValueError("Expected two ProRes pictures")
    packets = [payload[u["offset"]:u["offset"] + u["size"]] for u in units]
for index, packet in enumerate(packets):
    (fixture / f"packet-{index:02d}.bin").write_bytes(packet)

decoder_format = "nv12" if mode == "hevc" else "yuv422p10le"
decoded = subprocess.check_output(FFMPEG + [
    "-v", "error", "-threads", "2", "-c:v", mode, "-i", source, "-map", "0:v:0",
    "-pix_fmt", decoder_format, "-f", "rawvideo", "-",
])
if mode == "prores":
    frame_size = 4 * LUMA
    if len(decoded) != 2 * frame_size:
        raise ValueError("Expected two decoded ProRes rasters")
    decoded = prores_nv12(decoded[:frame_size]) + prores_nv12(decoded[frame_size:])
(fixture / "decoded.nv12").write_bytes(decoded)
PYTHON
        if [[ $codec == prores ]]; then
            top=prores_transcode_axi
            flags=(-GDECODER_LANES=2 -GWRITE_GATHER_LINES=16 -CFLAGS -DPRORES_INPUT)
        else
            top=hevc_natural_scale_encode_axi
        fi
        verilator --cc --exe --build -j 2 -Wno-fatal --assert --top-module "$top" \
            -GREAD_BURST_BEATS=32 --Mdir obj_decode "${flags[@]}" \
            "$root"/rtl/common/*.sv "$root"/rtl/"$codec"/*.sv "$here/scaled_capture.cpp" > build-decode.log 2>&1
        timeout 180s "./obj_decode/V$top" \
            fixture/packet-00.bin fixture/packet-01.bin fixture/decoded.nv12 fixture/scaled.nv12 \
            rtl-scaled.nv12 | tee decode.log
        python3 "$here/avc_fixture.py" generate rtl-scaled.nv12 .
        timeout 90s ../obj_avc_encode/Vavc_pcm_encode hardware.h264 input.pcm | tee avc-encode.log
        cmp reference.h264 hardware.h264
        ffmpeg -nostdin -v error -xerror -y -threads 2 -i hardware.h264 \
            -pix_fmt nv12 -f rawvideo hardware-decoded.nv12
        cmp rtl-scaled.nv12 hardware-decoded.nv12
        sha256sum fixture/packet-*.bin rtl-scaled.nv12 hardware.h264 > outputs.sha256
        printf 'SCU200_STAGED_%s_TO_AVC_PASS\n' "${codec^^}"
    )
}

build_avc encode
if [[ $mode == hevc-to-avc ]]; then
    decode_to_avc hevc "$source"
    exit 0
fi

python3 "$root/tests/make_raster.py"
if [[ $mode == hevc-synthetic ]]; then
    head -c 12441600 input.nv12 > first.nv12
    cat first.nv12 first.nv12 > repeat.nv12
    options='pools=none:frame-threads=1:ctu=32:min-cu-size=16:max-tu-size=32:tu-inter-depth=1:tu-intra-depth=1'
    options+=':aud=1:bframes=0:wpp=0:sao=0:no-deblock=1:repeat-headers=1:info=0:log-level=error'
    options+=':keyint=2:min-keyint=2:scenecut=0:open-gop=0:ref=1:weightp=0:temporal-mvp=0:max-merge=2'
    ffmpeg -nostdin -v error -xerror -y -f rawvideo -pixel_format nv12 -video_size 3840x2160 \
        -framerate 30 -i repeat.nv12 -frames:v 2 -pix_fmt yuv420p -c:v libx265 \
        -preset ultrafast -profile:v main -qp 40 -x265-params "$options" -f hevc synthetic.hevc
    decode_to_avc hevc "$PWD/synthetic.hevc"
    exit 0
fi

ffmpeg -nostdin -v error -xerror -y -f rawvideo -pixel_format nv12 -video_size 3840x2160 \
    -framerate 30 -i input.nv12 -vf 'select=not(eq(n\,1))' -frames:v 2 \
    -c:v prores_ks -threads 1 -filter_threads 1 -profile:v standard -mbs_per_slice 8 \
    -pix_fmt yuv422p10le prores.mov
decode_to_avc prores "$PWD/prores.mov"

# Use an independent changing AVC input with Annex B emulation-prevention cases.
mkdir avc-input
(
    cd avc-input
    cp ../scaled.nv12 .
    python3 - <<'PYTHON'
from pathlib import Path
with Path("scaled.nv12").open("r+b") as samples:
    samples.write(bytes([0, 0, 1, 0, 0, 3, 0, 0, 2, 0, 0, 0]))
PYTHON
    python3 "$here/avc_fixture.py" generate scaled.nv12 .
    ffmpeg -nostdin -v error -xerror -y -threads 2 -i reference.h264 \
        -pix_fmt nv12 -f rawvideo stock-decoded.nv12
    cmp scaled.nv12 stock-decoded.nv12
)
build_avc decode
timeout 90s ./obj_avc_decode/Vavc_pcm_decode decoded.pcm avc-input/packet-*.h264 | tee avc-decode.log
cmp avc-input/input.pcm decoded.pcm
python3 "$here/avc_fixture.py" raster decoded.pcm avc-decoded.nv12
cmp avc-input/stock-decoded.nv12 avc-decoded.nv12
timeout 90s ./obj_avc_encode/Vavc_pcm_encode avc-to-avc.h264 decoded.pcm | tee avc-roundtrip.log
cmp avc-input/reference.h264 avc-to-avc.h264
printf 'SCU200_STAGED_AVC_TO_AVC_PASS\n'

verilator --cc --exe --build -j 2 -Wno-fatal --assert --top-module color_hd_spatial \
    -GINTER_RESIDUALS=1 -GEXACT_RATE=1 --Mdir obj_av1 \
    "$root"/rtl/common/{color_hd_spatial,tile_size_counter,entropy_step,tile_bytes}.sv \
    "$here/native_av1.cpp" > build-av1.log 2>&1
timeout 90s ./obj_av1/Vcolor_hd_spatial avc-decoded.nv12 avc-to-av1.obu | tee av1.log
python3 "$root/tests/check_hd.py" avc-decoded.nv12 avc-to-av1.obu 3 \
    --spatial --spatial-exact --report av1-verification.json
printf 'SCU200_STAGED_AVC_TO_AV1_PASS\n'

# The software endpoint checks the raster contract for a future HEVC encoder.
ffmpeg -nostdin -v error -xerror -y -f rawvideo -pixel_format nv12 -video_size 1920x1080 \
    -framerate 30 -i avc-decoded.nv12 -pix_fmt yuv420p -c:v libx265 -threads 1 -preset ultrafast \
    -x265-params 'pools=none:frame-threads=1:lossless=1:repeat-headers=1:bframes=0:log-level=error' \
    -f hevc avc-to-software.hevc
ffmpeg -nostdin -v error -xerror -y -threads 2 -i avc-to-software.hevc \
    -pix_fmt nv12 -f rawvideo hevc-decoded.nv12
cmp avc-decoded.nv12 hevc-decoded.nv12
printf 'SCU200_HYBRID_AVC_TO_HEVC_PASS\n'
sha256sum avc-input/reference.h264 avc-to-avc.h264 avc-decoded.nv12 avc-to-av1.obu avc-to-software.hevc > outputs.sha256
